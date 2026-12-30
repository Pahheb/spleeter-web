"""Replay real benchmark Q/K/V layouts with synthetic values, offline."""
import argparse
import json
from contextlib import nullcontext
from pathlib import Path
from statistics import median
import time

import torch
from torch.nn import functional as F
from torch.nn.attention import SDPBackend, sdpa_kernel

from api.profiling import kernel_names


def layouts(log):
    for line in log.read_text(errors='replace').splitlines():
        if 'QKV [[[' in line:
            yield json.loads(line.split('QKV ', 1)[1])
        if line.startswith('{"model":'):
            for entry in json.loads(line).get('profile', {}).get('qkv', []):
                yield entry['layout']


def context(name):
    if name == 'auto' or name.startswith('tile-'):
        return nullcontext()
    if name in ('aotriton', 'ck'):
        if name == 'ck' and not torch.backends.cuda.is_ck_sdpa_available():
            raise RuntimeError('No CK SDPA in this build')
        torch.backends.cuda.preferred_rocm_fa_library(name)
    return sdpa_kernel({'math': SDPBackend.MATH, 'efficient': SDPBackend.EFFICIENT_ATTENTION,
                        'aotriton': SDPBackend.FLASH_ATTENTION, 'ck': SDPBackend.FLASH_ATTENTION,
                        'flash': SDPBackend.FLASH_ATTENTION}[name])


def attention(mode, inputs):
    if mode.startswith('tile-'):
        from api.separators.tiled_attention import dense_attention
        tile = tuple(map(int, mode.split('-')[1:]))
        if tile not in ((32, 32, 4), (64, 32, 4), (64, 64, 4), (128, 32, 8)):
            raise ValueError('Unknown tile, use tile-64-32-4 for the worker shape')
        return dense_attention(*inputs, tile=tile)
    return F.scaled_dot_product_attention(*inputs)


def probe(layout, dtype, device, modes, profile):
    def barrier():
        if device == 'cuda':
            torch.cuda.synchronize()
        return time.perf_counter()

    tensors = [torch.empty_strided(shape, stride, dtype=dtype, device=device).normal_()
               for shape, stride, _ in layout]
    with context('math'):
        ref = F.scaled_dot_product_attention(*tensors)
    barrier()
    for mode in modes:
        result = dict(shape=list(tensors[0].shape), dtype=str(dtype), mode=mode)
        try:
            with context(mode):
                output = attention(mode, tensors)
                barrier()
                if profile:
                    with torch.profiler.profile() as prof:
                        attention(mode, tensors)
                        barrier()
                    result['kernels'] = kernel_names(prof)
                times = []
                for _ in range(3):
                    start = barrier()
                    attention(mode, tensors)
                    times.append(1000 * (barrier() - start))
                result.update(ms=median(times), max_error=(output - ref).abs().max().item())
        except (RuntimeError, ValueError, NotImplementedError) as exc:
            if 'out of memory' in str(exc).lower():
                raise
            result['failure'] = str(exc)[:240]
        print(json.dumps(result), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('logs', type=Path, nargs='+')
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cuda')
    parser.add_argument('--modes', nargs='+', default=['math', 'auto', 'efficient', 'aotriton', 'ck'])
    parser.add_argument('--types', nargs='+', default=['float32', 'bfloat16', 'float16'])
    parser.add_argument('--first-layout', action='store_true')
    parser.add_argument('--external-profiler', action='store_true')
    args = parser.parse_args()
    torch.manual_seed(0)
    with torch.inference_mode():
        for log in args.logs:
            for layout in layouts(log):
                for name in args.types:
                    probe(layout, getattr(torch, name), args.device, args.modes, not args.external_profiler)
                if args.first_layout:
                    break
