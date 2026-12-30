"""Private offline reference and adapter benchmarks. Use a disposable guarded worker."""
import argparse
import json
import resource
import time
from pathlib import Path

import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model')
    parser.add_argument('audio', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--precision', choices=['bf16', 'fp16', 'fp32'], default='bf16')
    parser.add_argument('--quality')
    parser.add_argument('--rows', type=int)
    parser.add_argument('--bounded', action='store_true')
    parser.add_argument('--cool', action='store_true')
    parser.add_argument('--stems', nargs='+')
    parser.add_argument('--seconds', type=float)
    parser.add_argument('--runs', type=int, default=1)
    parser.add_argument('--device', default='rocm')
    parser.add_argument('--reference', type=Path)
    args = parser.parse_args()
    import torch
    import soundfile
    import stem_fission
    from api.devices import resolve
    from api.separators.fission_weights import provision
    from api.quality import compare
    device = 'cpu' if resolve(args.device) == 'cpu' else 'cuda'
    pcm, rate = soundfile.read(args.audio, always_2d=True, dtype='float32')
    wave = torch.from_numpy(pcm.T.copy())
    if args.seconds:
        wave = wave[:, :round(rate * args.seconds)]
    spec = stem_fission.MODELS[args.model]
    folder = provision(spec.encoder_weights).parent
    for names, weight in spec.separator_weights.items():
        if not args.stems or spec.residual in args.stems or set(names).intersection(args.stems):
            provision(weight)
    dtype = {'bf16': torch.bfloat16, 'fp16': torch.float16, 'fp32': torch.float32}[args.precision]

    def stamp():
        if device == 'cuda':
            torch.cuda.synchronize()
        return time.monotonic()

    start = stamp()
    model = stem_fission.StemSeparator.from_pretrained(
        args.model, quality=args.quality, device=device, dtype=dtype, stems=args.stems, weights_dir=folder)
    print('load', stamp() - start, 'dtype', next(model.encoder.parameters()).dtype, flush=True)
    if args.rows:
        from api.separators.stem_fission_separator import limit_rows
        limit_rows(model, args.rows)
    if args.cool and device == 'cuda':
        # Optional spacing for guarded validation. Timings include these delays.
        def pace(module, inputs, output):
            stamp()
            time.sleep(0.02 if args.rows else 0.13)
        for network in [model.encoder, *model.separators.values()]:
            for layer in network.modules():
                if type(layer).__name__ in ('EncoderBlock', 'TransformerBlock', 'SpectralAttention', 'Adapter'):
                    layer.register_forward_hook(pace)
    from contextlib import nullcontext
    from api.separators.stem_fission_separator import bounded_attention
    if args.cool and device == 'cuda':
        class Pace(torch.overrides.TorchFunctionMode):
            def __torch_function__(self, func, types, args=(), kwargs=None):
                start = stamp()
                out = func(*args, **(kwargs or {}))
                elapsed = stamp() - start
                if elapsed > .005:
                    time.sleep(min(.45, elapsed * 1.5))
                return out
    for run in range(args.runs):
        start = stamp()
        with Pace() if args.cool and device == 'cuda' else nullcontext():
            with bounded_attention(2**24) if args.bounded else nullcontext():
                result = model.separate(wave, rate)
        seconds = stamp() - start
        arrays = {key: value.numpy() for key, value in result.items()}
        assert all(v.shape == (2, wave.size(-1)) and np.isfinite(v).all() for v in arrays.values())
        print(json.dumps(dict(run=run, seconds=seconds, rtf=seconds * rate / wave.size(-1),
                              rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                              peak_bytes=torch.cuda.max_memory_allocated() if device == 'cuda' else 0)))
        if args.reference:
            with np.load(args.reference) as ref:
                print(json.dumps({key: compare(value, ref[key]) for key, value in arrays.items()}))
        if not run:
            with args.output.open('xb') as handle:
                np.savez(handle, **arrays)


if __name__ == '__main__':
    main()
