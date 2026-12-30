"""Policy for new mix jobs. Effective precision is resolved inside the inference child."""
from . import fission as sf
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
SELECTABLE = ((AUTO, 'Automatic'), ('bf16', 'BF16'), (FP16, 'Optimized (FP16)'), (FP32, 'Reference (FP32)'))
EFFECTIVE = ((FP16, 'FP16'), (FP32, 'FP32'), ('bf16', 'BF16'))


def family_for(separator):
    if separator in sf.MODELS:
        return 'STEM_FISSION'
    if separator == 'deformer':
        return 'DEFORMER'
    if separator.startswith('bs_roformer'):
        return 'BS_ROFORMER'
    return None


def worker_choices(legacy_cpu):
    # ROCM_ARCH is a build argument in the slow image. The API's environment
    # cannot prove which device the worker actually sees.
    import subprocess
    import sys
    arch = ''
    if any(requested(name, legacy_cpu) in ('rocm', 'auto') for name in ('deformer', 'bs_roformer')):
        try:
            arch = subprocess.check_output([sys.executable, '-c', '''
import torch
from api.job_precision import supports_fp16
if torch.version.hip and torch.cuda.is_available() and supports_fp16('rocm'):
    print(torch.cuda.get_device_properties(0).gcnArchName.split(':')[0])
'''], text=True, timeout=60).strip()
        except (OSError, subprocess.SubprocessError):
            LOG.exception('Worker precision probe failed')
    return advertised(legacy_cpu, arch)


def advertised(legacy_cpu, arch=None):
    """Report configured worker capabilities without initializing the API process's GPU."""
    arch = os.getenv('ROCM_ARCH') if arch is None else arch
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
    if separator in sf.MODELS:
        import torch
        bf16 = backend != 'cpu' and torch.cuda.is_bf16_supported()
        chosen = ('bf16' if bf16 else FP32) if selection == AUTO else selection
        if chosen != FP32 and not (bf16 and chosen == 'bf16'):
            raise ValueError(f'Stem Fission {chosen} unavailable on {backend}')
        return Inference(chosen, 'native', 'reference')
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
