"""Opt-in local benchmark. Raw reference arrays must stay outside the repository."""
import argparse
from contextlib import nullcontext
import json
from importlib.util import find_spec
import os
import random
import resource
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    models = ['htdemucs', 'htdemucs_ft', 'hdemucs_mmi', 'mdx_extra', 'bs_roformer_6s', 'bs_roformer']
    if find_spec('api.separators.deformer_separator'):
        from .stems import CHECKPOINTS
        models.extend('deformer_' + key for key in CHECKPOINTS)
    parser.add_argument('model', choices=models)
    parser.add_argument('audio', type=Path)
    parser.add_argument('--device', choices=['cpu', 'rocm', 'cuda'], default='cpu')
    parser.add_argument('--cool', action='store_true', help='Space GPU operations during thermal validation')
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--shifts', type=int, default=0)
    parser.add_argument('--overlap', type=float, choices=[n / 8 for n in range(8)],
                        help='Fraction of the window, independent of any upstream overlap divisor')
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--tta', action='store_true', help='BS-only channel flip and polarity ensemble')
    parser.add_argument('--reference', type=Path, help='Compare with .npy on either device, create missing CPU reference')
    parser.add_argument('--save-output', type=Path, help='Write private raw outputs from either backend')
    parser.add_argument('--lowmem', action='store_true', help='Use optional ZFTurbo DeFormerLowMem')
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument('--profile', action='store_true', help='Instrument the first pass only')
    profiles.add_argument('--operator-profile', action='store_true', help='Detailed memory and dispatch on short probes')
    parser.add_argument('--threads', type=int)
    parser.add_argument('--truth', type=Path, help='Aligned native ground truth in reference order')
    from .performance import ATTENTION, PRECISIONS
    parser.add_argument('--attention', choices=ATTENTION)
    parser.add_argument('--precision', choices=PRECISIONS)
    parser.add_argument('--rotary', choices=('reference', 'complex'))
    parser.add_argument('--stems', nargs='+', help='Decode a subset of native names for a static mix')
    parser.add_argument('--batch-size', type=int)
    parser.add_argument('--slice-elements', type=int)
    parser.add_argument('--slots', type=int)
    parser.add_argument('--attention-rows', type=int)
    parser.add_argument('--mlp-rows', type=int, help='Independent positions per joint MLP call')
    parser.add_argument('--tuning-file', type=Path, help='Read a private ROCm TunableOp CSV, no online tuning')
    parser.add_argument('--compile', choices=('ff', 'transformer', 'fusion', 'bottleneck'))
    args = parser.parse_args()
    if args.compile and (args.profile or args.operator_profile):
        parser.error('Profile and compile in separate runs to avoid tracing instrumentation')
    if args.compile and not (args.model.startswith('deformer_') or args.model.startswith('bs_roformer')):
        parser.error('Compilation probes require DeFormer or BS-RoFormer')
    if args.compile and args.lowmem and args.compile == 'bottleneck':
        parser.error('ZFTurbo bypasses the original bottleneck forward')
    family = 'DEFORMER' if args.model.startswith('deformer_') else 'BS_ROFORMER'
    if args.batch_size is not None:
        if family != 'DEFORMER' and not args.model.startswith('bs_roformer'):
            parser.error('Batch override requires DeFormer or BS-RoFormer')
        key = 'DEFORMER_LOWMEM' if args.lowmem else family
        os.environ[key + '_BATCH_SIZE'] = str(args.batch_size)
    if args.slots is not None and not args.lowmem:
        parser.error('Slots require --lowmem')
    if args.slice_elements is not None and args.lowmem:
        parser.error('Activation slicing is for Meta. Use --attention-rows and --mlp-rows for LowMem.')
    for key, value in (('SLICE_ELEMENTS', args.slice_elements), ('ATTENTION_ROWS', args.attention_rows),
                       ('SLOTS_PER_DECODE', args.slots), ('MLP_ROWS', args.mlp_rows)):
        if value is not None:
            if family != 'DEFORMER':
                parser.error('DeFormer tuning requires a DeFormer model')
            os.environ['DEFORMER_' + key] = str(value)
    if args.precision or args.attention or args.rotary:
        if family != 'DEFORMER' and not args.model.startswith('bs_roformer'):
            parser.error('Precision and attention settings require DeFormer or BS-RoFormer')
        if args.rotary:
            os.environ[family + '_ROTARY'] = args.rotary
        if args.precision:
            os.environ[family + '_PRECISION'] = args.precision
        if args.attention:
            os.environ[family + '_ATTENTION'] = args.attention
    if args.threads is not None:
        if args.threads < 1:
            parser.error('Threads must be positive')
        for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
            os.environ[key] = str(args.threads)
    if args.truth and not args.reference:
        parser.error('Ground truth requires a matching reference')
    if args.reference and not args.reference.exists() and (args.device != 'cpu' or args.truth):
        parser.error('Missing reference')
    if args.lowmem and not args.model.startswith('deformer_'):
        parser.error('--lowmem requires a DeFormer checkpoint')
    if args.shifts < 0:
        parser.error('Shifts cannot be negative')
    if args.runs < 0:
        parser.error('Use zero for first-pass only')
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'django_react.settings')
    import django
    django.setup()
    import torch
    from .devices import resolve
    from .tasks import get_separator
    if args.threads:
        torch.set_num_threads(args.threads)
    device = resolve(args.device)
    gpu = device != 'cpu'

    def clock():
        if gpu:
            torch.cuda.synchronize()
        return time.perf_counter()

    tuning = None
    if args.tuning_file:
        if device != 'rocm':
            parser.error('TunableOp replay requires the ROCm worker')
        from .tuning import replay_tuning
        tuning = replay_tuning(args.tuning_file)
    if gpu:
        torch.cuda.reset_peak_memory_stats()

    if args.model == 'bs_roformer' and args.stems:
        parser.error('Use the native six-stem mode for selective decoding benchmarks.')
    model_id = args.model
    options = {} if model_id.startswith('bs_roformer') else dict(random_shifts=args.shifts)
    if model_id.startswith('deformer_'):
        options = dict(mode=12, overlap=0.5, checkpoint=model_id[len('deformer_'):])
        if args.lowmem:
            options['lowmem'] = True
        model_id = 'deformer'
    separator = get_separator(model_id, options, 0, not gpu)
    if args.tta and not model_id.startswith('bs_roformer'):
        parser.error('TTA requires BS-RoFormer')
    if args.overlap is not None:
        if model_id == 'deformer':
            separator.args['overlap'] = options['overlap'] = args.overlap
        elif model_id.startswith('bs_roformer'):
            separator.overlap_fraction = args.overlap
        else:
            separator.overlap = args.overlap
    mode = getattr(separator, 'performance', None)
    if getattr(separator, 'compile', 'off') != 'off':
        parser.error('Unset BS_ROFORMER_COMPILE and use --compile for isolated measurements')
    if mode:
        options.update(attention=mode.attention, rotary=mode.rotary)
        if args.compile and (mode.attention == 'tiled' or
                             (mode.attention == 'auto' and mode.precision != 'fp32' and device == 'rocm')):
            parser.error('Use native SDPA for Inductor trials, separately from tiled attention')
    start = clock()
    model = separator.load() if model_id == 'deformer' else separator.get_model()
    loaded = clock()
    compilation = {}
    if args.compile:
        from .compilation import prepare
        compilation = prepare(model.model if model_id == 'deformer' else model, args.compile)
    prepared = clock()
    if model_id == 'deformer':
        options.update(attention_rows=getattr(model.model, 'attention_chunk_rows', separator.rows),
                       mlp_rows=separator.mlp_tokens, slots=getattr(model.model, 'slots_per_decode', None),
                       batch_size=separator.batch, low_memory='zfturbo' if separator.zfturbo else separator.low,
                       slice_elements=None if separator.zfturbo else separator.slice_elements)
    elif model_id.startswith('bs_roformer'):
        options.update(batch_size=int(separator.config.inference.batch_size),
                       overlap=1 - separator.geometry()[1] / separator.geometry()[0],
                       stride=separator.geometry()[1], length=separator.geometry()[0], tta=args.tta,
                       segment_frames=int(separator.config.inference.dim_t))
    else:
        options.update(segment=separator.segment, overlap=separator.overlap)

    native = []
    if model_id == 'deformer':
        from .stems import NATIVE
        native = list(NATIVE)
    elif model_id.startswith('bs_roformer'):
        native = list(separator.config.training.instruments)
    names = args.stems or native
    if args.stems and (len(set(names)) != len(names) or not set(names).issubset(native)):
        parser.error('Expected distinct native stem names')
    if native:
        options['names'] = list(separator._groups()) if model_id == 'bs_roformer' else names

    # Fixed FFmpeg stereo decode for all backends. Benchmark model time independently of codecs.
    pcm = subprocess.check_output(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(args.audio),
                                   '-ar', '44100', '-ac', '2', '-f', 'f32le', '-'])
    wave = torch.from_numpy(np.frombuffer(pcm, dtype='<f4').copy().reshape(-1, 2).T).contiguous()
    del pcm

    def infer():
        if args.cool and gpu:
            from .separators.stem_fission_separator import paced
            with paced():
                return infer_once()
        return infer_once()

    def infer_once():
        random.seed(args.seed)
        torch.manual_seed(args.seed)
        if model_id == 'deformer':
            return list(separator.infer(model, wave, 44100, names).values())
        if model_id.startswith('bs_roformer'):
            values = separator.demix(wave.numpy(), model, names)
            if args.tta:
                flipped = separator.demix(wave.flip(0).numpy(), model, names)
                inverted = separator.demix((-wave).numpy(), model, names)
                values = {k: (v + flipped[k][::-1] - inverted[k]) / 3 for k, v in values.items()}
            if model_id == 'bs_roformer':
                values = separator._get_output_stems(values)
            return [torch.from_numpy(x) for x in values.values()]
        return list(separator.infer(model, wave))

    profile = {}
    tracing = nullcontext()
    if args.operator_profile:
        from .profiling import profile_operators
        tracing = profile_operators(profile)
    elif args.profile:
        from .profiling import profile_window
        tracing = profile_window(model.model if model_id == 'deformer' else model, gpu, profile)
    windows = []

    def count_windows(module, inputs):
        windows.append(inputs[0].shape[0])

    counter = nullcontext()
    if native:
        network = model.model if model_id == 'deformer' else model
        counter = network.register_forward_pre_hook(count_windows)
    decoded = clock()
    with counter, tracing:
        values = infer()
    first = clock()
    if compilation:
        compilation['first_graphs'] = len(compilation['backend_s'])
    with tempfile.TemporaryDirectory() as tmp:
        for i, value in enumerate(values):
            if value.shape != wave.shape or not torch.isfinite(value).all():
                raise RuntimeError(f'Invalid output {i}: {value.shape}')
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'f32le', '-ar', '44100', '-ac', '2',
                            '-i', '-', '-c:a', 'pcm_f32le', str(Path(tmp, f'{i}.wav'))],
                           input=value.T.contiguous().numpy().tobytes(), check=True)
    end = clock()
    if args.runs:
        del values
    timings = []
    for i in range(args.runs):
        t = clock()
        values = infer()
        timings.append(clock() - t)
        if any(value.shape != wave.shape or not torch.isfinite(value).all() for value in values):
            raise RuntimeError('Invalid timed model output')
        if i < args.runs - 1:
            del values
    if compilation:
        from .compilation import summarize
        summarize(compilation)
    duration = wave.size(-1) / 44100
    median = statistics.median(timings) if timings else None
    frames = wave.size(-1)
    if model_id == 'deformer':
        boundaries = model._window_starts(max(frames, model.cfg.segment_samples))
    elif model_id.startswith('bs_roformer'):
        length, stride, _ = separator.geometry()
        margin = length - stride
        pad = margin if frames > 2 * margin else 0
        boundaries = [i - pad for i in range(0, frames + 2 * pad, stride)]
    else:
        from .separators.demucs_schedule import schedule
        options['names'] = list(model.sources)
        config = schedule(model, frames, dict(seed=args.seed, overlap=separator.overlap,
                                               shifts=args.shifts), separator.segment)
        boundaries = sorted({i - stream['trim'] for stream in config['streams']
                             for i in range(0, stream['frames'], stream['stride'])})
        options['streams'] = config['streams']
    report = dict(boundaries=boundaries, model=args.model, seed=args.seed, cooled=args.cool and gpu, options=options, runtime=torch.__version__, backend=device,
                  gpu=torch.cuda.get_device_name() if gpu else None, precision=mode.precision.upper() if mode else 'FP32',
                  profile=profile, tuning=tuning, threads=torch.get_num_threads(), compilation=compilation,
                  windows=sum(windows) or None, batches=len(windows) or None,
                  warm_per_window_s=median/sum(windows) if windows and timings else None,
                  setup_s=prepared-loaded, decode_s=decoded-prepared, first_s=first-decoded,
                  validate_encode_s=end-first,
                  frames=wave.size(-1), channels=2, stems=len(values), duration_s=duration,
                  load_s=loaded-start, decode_and_first_inference_s=first-loaded,
                  inference_s=timings, median_s=median, end_to_end_s=end-start, rtf=median/duration if timings else None,
                  peak_allocated_bytes=torch.cuda.max_memory_allocated() if gpu else None,
                  peak_reserved_bytes=torch.cuda.max_memory_reserved() if gpu else None,
                  host_max_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  finite=all(bool(torch.isfinite(v).all()) for v in values))
    if not report['finite']:
        raise RuntimeError('Non-finite samples in timed inference')
    if args.save_output:
        with args.save_output.open('xb') as handle:
            np.save(handle, np.stack([v.numpy() for v in values]), allow_pickle=False)
    if args.reference:
        if args.reference.exists():
            from .quality import compare
            ref = np.load(args.reference, mmap_mode='r', allow_pickle=False)
            if args.stems and len(ref) == len(native):
                ref = ref[[native.index(name) for name in names]]
            if ref.shape != (len(values), *wave.shape):
                raise ValueError('Reference shape mismatch')
            truth = np.load(args.truth, mmap_mode='r', allow_pickle=False) if args.truth else None
            if truth is not None and args.stems and len(truth) == len(native):
                truth = truth[[native.index(name) for name in names]]
            if truth is not None and truth.shape != ref.shape:
                raise ValueError('Truth shape mismatch')
            report['differences'] = [compare(value.numpy(), ref[i], truth[i] if truth is not None else None)
                                     for i, value in enumerate(values)]
        else:
            with args.reference.open('xb') as handle:
                np.save(handle, np.stack([v.numpy() for v in values]), allow_pickle=False)
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
