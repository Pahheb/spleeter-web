"""Optional HIP inference kernel for dense, unmasked, 64-channel self-attention.

All key positions participate in online softmax. Maxima, normalization, score
products and output accumulators use FP32. Only the two dot product inputs
use the explicitly requested mixed precision.
"""
import torch
import triton
import triton.language as tl
from triton.compiler.errors import CompilationError
from triton.runtime.errors import OutOfResources


@triton.jit
def _dense_attention(Q, K, V, Out, N: tl.constexpr, H: tl.constexpr,
                     QB: tl.constexpr, QH: tl.constexpr, QT: tl.constexpr,
                     VB: tl.constexpr, VH: tl.constexpr, VT: tl.constexpr,
                     M: tl.constexpr, B: tl.constexpr):
    rows = tl.program_id(0) * M + tl.arange(0, M)
    bh = tl.program_id(1)
    channels = tl.arange(0, 64)
    base = (bh // H) * QB + (bh % H) * QH
    vbase = (bh // H) * VB + (bh % H) * VH
    offset = base + rows[:, None] * QT + channels[None, :]
    q = tl.load(Q + offset, rows[:, None] < N, other=0.)
    maximum = tl.full((M,), -float("inf"), tl.float32)
    denominator = tl.full((M,), 0., tl.float32)
    values = tl.full((M, 64), 0., tl.float32)
    for i in range(0, tl.cdiv(N, B)):
        cols = i * B + tl.arange(0, B)
        k = tl.load(K + base + cols[:, None] * QT + channels[None, :], cols[:, None] < N, other=0.)
        scores = tl.dot(q, tl.trans(k), input_precision="ieee") * 0.125
        scores = tl.where(cols[None, :] < N, scores, -float("inf"))
        peak = tl.maximum(maximum, tl.max(scores, 1))
        weights = tl.exp(scores - peak[:, None])
        factor = tl.exp(maximum - peak)
        denominator = denominator * factor + tl.sum(weights, 1)
        v = tl.load(V + vbase + cols[:, None] * VT + channels[None, :], cols[:, None] < N, other=0.)
        values = tl.dot(weights.to(v.dtype), v, acc=values * factor[:, None], input_precision="ieee")
        maximum = peak
    tl.store(Out + offset, values / denominator[:, None], rows[:, None] < N)


def dense_attention(q, k, v, tile=(64, 32, 4)):
    # The standalone profiler also calls this entry point directly.
    if not (q.is_cuda and torch.version.hip and q.device == k.device == v.device
            and q.ndim == 4 and q.shape == k.shape == v.shape and q.shape[-1] == 64
            and q.dtype == k.dtype == v.dtype and q.stride() == k.stride()
            and q.stride(-1) == v.stride(-1) == 1 and q.numel() > 0):
        raise ValueError('Expected matching HIP self-attention tensors with 64 channels')
    rows, cols, warps = tile
    batch, heads, length, _ = q.shape
    out = torch.empty_like(q)
    # The supported layouts are dense across Q/K. V may share a packed QKV projection.
    if out.stride() != q.stride():
        raise ValueError('Non-dense Q layout')
    try:
        with torch.cuda.device(q.device):
            _dense_attention[(triton.cdiv(length, rows), batch * heads)](
                q, k, v, out, length, heads, *q.stride()[:3], *v.stride()[:3],
                rows, cols, num_stages=1, num_warps=warps)
    except (CompilationError, OutOfResources) as exc:
        # A compiler rejection is safe to retry. Never retry a device fault.
        raise ValueError('Triton rejected this attention kernel') from exc
    return out
