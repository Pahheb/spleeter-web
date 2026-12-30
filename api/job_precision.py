"""Policy for new mix jobs. Effective precision is resolved inside the inference child."""
import logging
import os
from dataclasses import replace
from importlib.util import find_spec

from .devices import requested
from .performance import Inference

LOG = logging.getLogger(__name__)
AUTO = 'auto'
FP16 = 'fp16'
FP32 = 'fp32'
VALIDATED_ARCHES = {'gfx1103'}
SELECTABLE = ((AUTO, 'Automatic'), (FP16, 'Optimized (FP16)'), (FP32, 'Reference (FP32)'))
EFFECTIVE = ((FP16, 'FP16'), (FP32, 'FP32'), ('bf16', 'BF16'))


def family_for(separator):
    if separator == 'deformer':
        return 'DEFORMER'
    if separator.startswith('bs_roformer'):
        return 'BS_ROFORMER'
    return None


def advertised(legacy_cpu):
    """Report configured worker capabilities without initializing the API process's GPU."""
    arch = os.getenv('ROCM_ARCH')
    result = {}
    for model in ('deformer', 'bs_roformer'):
        family = family_for(model)
        available = arch in VALIDATED_ARCHES and requested(model, legacy_cpu) in ('rocm', 'auto')
        result[model] = {
            'fp16': available,
            'default': FP16 if available and os.getenv(family + '_PRECISION', AUTO) in ('', AUTO, FP16) else FP32,
        }
    return result


def supports_fp16(backend):
    if backend != 'rocm':
        return False
    import torch

    arch = (getattr(torch.cuda.get_device_properties(0), 'gcnArchName', None) or '').split(':')[0]
    return arch in VALIDATED_ARCHES and find_spec('triton') is not None


def job_policy(separator, args, selection, backend):
    family = family_for(separator)
    if not family:
        return None
    if not selection:
        # Legacy queued rows keep their previous worker policy.
        return Inference.read(family)

    eligible = not args.get('lowmem', False) and supports_fp16(backend)
    default = os.getenv(family + '_PRECISION') or AUTO
    if default == 'bf16':
        # The earlier optional experimental mode is still usable in offline
        # comparisons and legacy jobs. New mix jobs expose two choices.
        default = FP32
    if default not in (AUTO, FP16, FP32):
        raise ValueError(f'{family}_PRECISION must be auto, fp16 or fp32 for mix jobs')
    preferred = (FP16 if eligible else FP32) if default == AUTO else default
    chosen = preferred if selection == AUTO else selection
    precision = chosen if chosen != FP16 or eligible else FP32
    if chosen != precision:
        LOG.warning('FP16 unavailable for this job on %s. Using FP32.', backend)

    # Reuse worker control validation. Math SDPA remains available under auto.
    base = Inference.read(family, precision=precision,
                          attention_default='auto' if backend == 'rocm' else 'reference',
                          rotary_default='complex' if backend == 'rocm' else 'reference')
    if base.attention == 'tiled' and precision == FP32:
        base = replace(base, attention='reference')
    return base
