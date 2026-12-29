"""Scope SDPA interception to the inference thread, including external DeFormer layers."""
import logging

import torch
from torch.overrides import TorchFunctionMode

LOG = logging.getLogger(__name__)


class TiledAttention(TorchFunctionMode):
    def __init__(self):
        super().__init__()
        self.disabled = False
        self.calls = self.fallbacks = 0

    def __torch_function__(self, func, types, args=(), kwargs=None):
        kwargs = kwargs or {}
        if getattr(func, '__name__', '') != 'scaled_dot_product_attention':
            return func(*args, **kwargs)
        plain = len(args) == 3 and not (kwargs.keys() - {'dropout_p'}) and not kwargs.get('dropout_p')
        if not self.disabled and plain:
            q, k, v = args
            if (q.is_cuda and torch.version.hip and q.device == k.device == v.device
                    and q.ndim == 4 and q.shape == k.shape == v.shape and q.shape[-1] == 64
                    and q.stride(-1) == k.stride(-1) == v.stride(-1) == 1
                    and v.dtype in (torch.float16, torch.bfloat16)
                    and torch.is_autocast_enabled('cuda') and not torch.is_grad_enabled()):
                # Meta promotes Q/K while computing norms and rotary embeddings.
                # Match the casts at the autocast SDPA boundary.
                q, k = q.to(v.dtype), k.to(v.dtype)
                if q.stride() == k.stride():
                    try:
                        from .tiled_attention import dense_attention
                        out = dense_attention(q, k, v)
                    except (ImportError, ValueError) as exc:
                        self.disabled = True
                        LOG.warning('Tiled attention unavailable, using native SDPA: %s', exc)
                    else:
                        self.calls += 1
                        return out
        self.fallbacks += 1
        return func(*args, **kwargs)
