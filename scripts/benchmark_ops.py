"""Offline, single-operator trials on native model layouts. Run in an isolated worker."""
import argparse
import json
import os
import statistics
import time
from pathlib import Path

import torch

from api.devices import resolve


def clock(gpu):
    if gpu:
        torch.cuda.synchronize()
    return time.perf_counter()


def run(name, fn, inputs, args, device, compare=None):
    gpu = device == 'cuda'
    with torch.inference_mode():
        start = clock(gpu)
        out = fn(*inputs)
        cold = clock(gpu) - start
        if not torch.isfinite(out).all():
            raise ValueError(f'Non-finite {name}')
        times = []
        for _ in range(args.repeats):
            start = clock(gpu)
            fn(*inputs)
            times.append(clock(gpu) - start)
        elapsed = statistics.median(times)
        result = dict(name=name, cold=cold, warm=elapsed, inputs=[list(t.shape) for t in inputs],
                      precision=str(inputs[0].dtype), runtime=torch.__version__, gpu=gpu)
        if compare is not None:
            ref, baseline = compare
            result['max_abs'] = (ref - out).abs().max().item()
            result['speedup'] = baseline / elapsed
            if baseline > elapsed:
                result['break_even_calls'] = max(0, cold - elapsed) / (baseline - elapsed)
        print(json.dumps(result), flush=True)
        return out, elapsed


def gemms(args, device):
    if args.blas:
        print('BLAS preference', torch.backends.cuda.preferred_blas_library(args.blas), flush=True)
    if args.tune:
        tuner = torch.cuda.tunable
        tuner.set_filename(str(args.tune))
        tuner.set_max_tuning_duration(15)
        tuner.set_max_tuning_iterations(3)
    shapes = [('bs_ff', 62 * 1101, 256, 1024), ('s_qkv', 3 * 2088, 512, 1536),
              ('s_ff', 3 * 2088, 512, 2048)]
    if args.projections:
        # Fixed batch one, native context and default HIP activation slicing.
        # Avoid online searches over the multi-GiB attention score matrices.
        shapes.extend([('bs_qkv', 62 * 1101, 256, 1536), ('bs_out', 62 * 1101, 512, 256),
                       ('bs_down', 62 * 1101, 1024, 256), ('s_out', 6264, 512, 512),
                       ('s_freq_qkv', 6696, 512, 1536), ('s_freq_out', 6696, 512, 512),
                       ('s_mlp_up', 6696, 512, 2048), ('s_mlp_down', 6696, 2048, 512)])
    for name, m, k, n in shapes:
        x = torch.randn(m, k, device=device)
        w = torch.randn(n, k, device=device) / k ** .5
        inputs = (x, w)
        if args.tune:
            tuner.enable(False)
        ref = run(name, torch.nn.functional.linear, inputs, args, device)
        if args.tune:
            tuner.enable(True)
            tuner.tuning_enable(True)
            run(name + '_tuned', torch.nn.functional.linear, inputs, args, device, ref)
    if args.tune:
        print('Tuning samples', len(tuner.get_results()), flush=True)


def layers(args, device):
    import django
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'django_react.settings')
    django.setup()
    from deformer import load_model
    from api.separators.deformer_separator import checkpoint
    model = load_model(checkpoint('s'), device=device).eval()
    freq, frames = model.cfg.latent_shape()
    channels = model.cfg.dims[-1]
    if args.probe == 'convolution':
        # Use the actual first decoder band's kernel and a strided view.
        layer = model.upsamplers[0].band_convs[0]
        from deformer.model.sparse import band_sizes, downsampled_size
        counts = band_sizes(model.cfg.nfft // 2 + 1, model.cfg.band_ratios)
        for _ in model.encoder:
            bins = [downsampled_size(n, b.stride, b.kernel) for n, b in zip(counts, model.cfg.bands)]
            counts = band_sizes(sum(bins), model.cfg.band_ratios)
        x = torch.randn(12, channels, freq, frames, device=device)[:, :, :bins[0]]
        reference = run('transpose', layer, (x,), args, device)
        run('transpose_nhwc', layer, (x.contiguous(memory_format=torch.channels_last),),
            args, device, reference)
        layer = model.encoder[-1].merge
        x = torch.randn(1, channels, freq, frames, device=device)
        reference = run('merge', layer, (x,), args, device)
        run('merge_nhwc', layer, (x.contiguous(memory_format=torch.channels_last),), args, device, reference)
        return
    if args.probe == 'fusion':
        layer = model.fusions[0]
        inputs = tuple(torch.randn(1, channels, freq, frames, device=device) for _ in range(2))
    elif args.probe == 'joint':
        # One complete time sequence row group inside the shared bottleneck.
        layer = model.bottleneck.blocks[0].time_attn
        inputs = (torch.randn(3, model.n_slots * frames, model.cfg.slot_width, device=device),)
    else:
        layer = model.bottleneck.blocks[0].mlp
        inputs = (torch.randn(3 * model.n_slots * frames, model.cfg.slot_width, device=device),)
    reference = run(args.probe, layer, inputs, args, device)
    compiled = torch.compile(layer, fullgraph=True, dynamic=False)
    run(args.probe + '_inductor', compiled, inputs, args, device, reference)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('probe', choices=('gemm', 'convolution', 'fusion', 'joint', 'mlp'))
    parser.add_argument('--device', choices=('rocm', 'cpu', 'cuda'), default='rocm')
    parser.add_argument('--blas', choices=('cublas', 'cublaslt'))
    parser.add_argument('--tune', type=Path)
    parser.add_argument('--projections', action='store_true')
    parser.add_argument('--repeats', type=int, default=5)
    options = parser.parse_args()
    if options.repeats < 1:
        parser.error('Expected at least one repetition')
    if options.tune and (options.device != 'rocm' or options.probe != 'gemm'):
        parser.error('TunableOp experiments use the ROCm GEMM probe')
    torch.manual_seed(0)
    target = 'cpu' if resolve(options.device) == 'cpu' else 'cuda'
    if options.probe == 'gemm':
        gemms(options, target)
    else:
        layers(options, target)
