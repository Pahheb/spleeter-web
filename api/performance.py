"""Worker-only inference controls. Web requests cannot supply compiler or backend flags."""
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import logging
import os

LOG = logging.getLogger(__name__)
ATTENTION = ('reference', 'auto', 'native', 'math', 'flash', 'efficient', 'aotriton', 'ck', 'tiled')
PRECISIONS = ('fp32', 'bf16', 'fp16')


def positive(key, default):
    value = int(os.getenv(key) or default)
    if value < 1:
        raise ValueError(f'{key} must be positive')
    return value


@dataclass(frozen=True)
class Inference:
    precision: str = 'fp32'
    attention: str = 'reference'
    rotary: str = 'reference'

    @classmethod
    def read(cls, family, precision=None, attention_default='reference', rotary_default='reference'):
        configured = os.getenv(family + '_PRECISION')
        mode = cls(precision or (configured if configured not in (None, '', 'auto') else 'fp32'),
                   os.getenv(family + '_ATTENTION') or attention_default,
                   os.getenv(family + '_ROTARY') or rotary_default)
        if mode.rotary not in ('reference', 'complex'):
            raise ValueError(f'Invalid {family} rotary implementation')
        if mode.precision not in PRECISIONS or mode.attention not in ATTENTION:
            raise ValueError(f'Invalid {family} precision or attention backend: {mode}')
        return mode

    def autocast(self, device):
        import torch
        if self.precision == 'fp32':
            return nullcontext()
        dtype = torch.bfloat16 if self.precision == 'bf16' else torch.float16
        return torch.autocast(device, dtype=dtype)

    @contextmanager
    def kernels(self, device):
        import torch
        from torch.nn.attention import SDPBackend, sdpa_kernel
        hip = device == 'cuda' and torch.version.hip
        name = self.attention
        if name == 'reference':
            name = 'math' if hip else 'native'
        LOG.info('Body precision=%s SDPA policy=%s', self.precision, name)
        adaptive = name == 'auto' and hip and self.precision != 'fp32'
        if adaptive or name == 'tiled':
            if not hip or self.precision == 'fp32':
                raise ValueError('Tiled attention requires a mixed-precision ROCm worker')
            from .separators.attention_policy import TiledAttention
            policy = TiledAttention(adaptive=adaptive)
            dispatch = nullcontext() if adaptive else sdpa_kernel(SDPBackend.MATH)
            with dispatch, policy:
                yield
            LOG.warning('Tiled SDPA calls=%d native calls=%d', policy.calls, policy.fallbacks)
            return
        previous = None
        if name in ('ck', 'aotriton'):
            if not hip or not hasattr(torch.backends.cuda, 'preferred_rocm_fa_library'):
                raise ValueError(f'{name} requires a compatible ROCm worker')
            if name == 'ck' and not getattr(torch.backends.cuda, 'is_ck_sdpa_available', lambda: False)():
                raise ValueError('This PyTorch build does not provide CK SDPA')
            previous = torch.backends.cuda.preferred_rocm_fa_library()
            torch.backends.cuda.preferred_rocm_fa_library(name)
            name = 'flash'
        # Native SDPA dispatch checks each call's device, dtype and layout.
        # Keep math eligible for auto. Strict overrides must fail visibly.
        choices = {'math': SDPBackend.MATH, 'flash': SDPBackend.FLASH_ATTENTION,
                   'efficient': SDPBackend.EFFICIENT_ATTENTION}
        try:
            with sdpa_kernel(choices[name]) if name in choices else nullcontext():
                yield
        finally:
            if previous is not None:
                torch.backends.cuda.preferred_rocm_fa_library(previous)
