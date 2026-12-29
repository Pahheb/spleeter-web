"""Opt-in instrumentation for the single-process benchmark, never the web worker."""
from collections import Counter
from contextlib import contextmanager, ExitStack
from time import perf_counter
from unittest.mock import patch


@contextmanager
def profile_window(model, gpu, report):
    """Measure nested stream intervals without a synchronization per operator.

    Exclusive times subtract children. These are elapsed intervals including
    possible host stalls, not summed GPU kernel durations. Trace one pass only.
    """
    import torch

    def stamp():
        if not gpu:
            return perf_counter()
        event = torch.cuda.Event(enable_timing=True)
        event.record()
        return event

    def elapsed(a, b):
        return a.elapsed_time(b) if gpu else 1000 * (b - a)

    stack = ['outside']
    intervals = []
    layouts = Counter()
    types = Counter()

    def trace(obj, name, label):
        original = getattr(obj, name)

        def call(*args, **kwargs):
            if label == 'sdpa':
                layout = tuple((tuple(t.shape), tuple(t.stride()), str(t.dtype)) for t in args[:3])
                layouts[layout] += 1
            stack.append(label)
            begin = stamp()
            result = original(*args, **kwargs)
            end = stamp()
            stack.pop()
            intervals.append((label, begin, end, stack[-1]))
            if label.startswith('Conv') or label in ('sdpa', 'Linear', 'STFT', 'iSTFT'):
                types[f'{label} {args[0].dtype} -> {result.dtype}'] += 1
            return result
        patches.enter_context(patch.object(obj, name, call))

    with ExitStack() as patches:
        for module in model.modules():
            name = type(module).__name__
            if name in ('JointAttention', 'RMSNorm', 'RotaryEmbedding', 'FeedForward',
                        'Linear', 'Conv2d', 'ConvTranspose2d', 'Conv1d', 'ConvTranspose1d',
                        'BandSplit', 'MaskEstimator', 'Attention',
                        'DeMixBottleneck', 'LayerNorm', 'GELU'):
                trace(module, 'forward', name)
            if name == 'JointFusionLayer':
                # Meta low_memory owns and removes this instance's forward.
                trace(module, '_fuse', name)
            if name == 'RotaryEmbedding':
                for key in ('rotate_queries_or_keys', 'rotate'):
                    if hasattr(module, key):
                        trace(module, key, 'rotate')
        for key in ('_encode', '_decode', '_stft', '_istft', '_bottleneck', '_decode_slots'):
            if hasattr(model, key):
                trace(model, key, key)
        trace(torch.nn.functional, 'scaled_dot_product_attention', 'sdpa')
        trace(torch, 'stft', 'STFT')
        trace(torch, 'istft', 'iSTFT')
        start = stamp()
        yield
        finish = stamp()
    if gpu:
        torch.cuda.synchronize()
    total = elapsed(start, finish)
    inclusive = Counter()
    exclusive = Counter(outside=total)
    for label, begin, end, parent in intervals:
        duration = elapsed(begin, end)
        inclusive[label] += duration
        exclusive[label] += duration
        exclusive[parent] -= duration
    report.update(ms=total, inclusive_ms=inclusive, dtypes=types,
                  exclusive_pct={k: 100 * v / total for k, v in exclusive.items()},
                  qkv=[dict(layout=k, calls=v) for k, v in layouts.items()])


@contextmanager
def profile_operators(report):
    """PyTorch operator costs for short probes. Never serialize audio or traces."""
    import torch

    with torch.profiler.profile(profile_memory=True) as profiler:
        yield
    result = {}
    for event in profiler.key_averages():
        key = event.key
        if key.startswith(('aten::', 'hip', 'cuda', 'triton_')):
            result[key] = dict(calls=event.count, host_us=event.self_cpu_time_total,
                               device_us=event.self_device_time_total,
                               host_bytes=event.self_cpu_memory_usage,
                               device_bytes=event.self_device_memory_usage)
    report['operators'] = result


def kernel_names(profiler):
    """Retain executed operators and kernel symbols, never profiler tensor contents."""
    return sorted({event.name for event in profiler.events()
                   if 'scaled_dot' in event.name or event.device_type.name in ('CUDA', 'HIP')})
