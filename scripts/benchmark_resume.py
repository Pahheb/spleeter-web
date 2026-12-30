"""Private, offline continuation comparison. Each invocation gets a fresh interpreter."""
import argparse
import json
import os
from pathlib import Path
import time
import uuid

import django
import numpy as np
from django.conf import settings
from django.core.management import call_command


def metrics(values, reference, starts):
    from api.quality import compare
    report = {}
    with np.load(reference, allow_pickle=False) as baseline:
        assert baseline.files == list(values), 'Unexpected stem order'
        for key, actual in values.items():
            ref = baseline[key]
            stats = compare(actual, ref)
            stats['exact'] = np.array_equal(actual, ref)
            # Peak residual step in a 20 ms region around each actual boundary.
            stats['boundary'] = max((float(np.max(abs(np.diff(
                (actual - ref)[:, max(0, i - 441):i + 441], axis=-1)), initial=0))
                                     for i in starts[1:]), default=0.)
            lag = []
            for x, y in zip(actual, ref):
                scores = [np.sum(x[32:-32] * y[32 + i:len(y) - 32 + i], dtype=np.float64)
                          for i in range(-32, 33)]
                lag.append(int(np.argmax(scores)) - 32 if any(scores) else None)
            stats['lag'] = lag
            report[key] = stats
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', choices=['bs_roformer_6s', 'deformer'])
    parser.add_argument('phase', choices=['reference', 'repeat', 'continuous', 'pause', 'resume'])
    parser.add_argument('signal', type=Path)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--cool', action='store_true', help='Space GPU layer groups for thermal validation only')
    args = parser.parse_args()
    args.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    split = args.phase in ('pause', 'resume')
    run = args.folder / ('split' if split else args.phase)
    run.mkdir(exist_ok=args.phase == 'resume')
    db = run / 'trial.sqlite3'
    if args.phase == 'resume' and not db.exists():
        parser.error('Missing paused trial')
    os.environ['RENDER_CHECKPOINT_DIR'] = str(run / 'regions')
    settings.DATABASES['default']['NAME'] = str(db)
    django.setup()
    from api import render_queue as rq
    from api.models import DynamicMix, SourceTrack, SourceFile, RenderJob, RenderQueue
    from api.checkpoints import Checkpoint
    from api.devices import resolve
    from api.tasks import get_separator
    from api.native_cache import digest
    from api.stems import NATIVE
    import soundfile as sf
    import torch

    bs = args.model == 'bs_roformer_6s'
    opts = {} if bs else dict(checkpoint='s', mode=12, overlap=settings.DEFORMER_OVERLAP)
    device = resolve(os.getenv('SEPARATION_DEVICE', 'cpu'))
    wave, rate = sf.read(args.signal, dtype='float32', always_2d=True)
    assert rate == 44100 and wave.shape[1] == 2
    wave = torch.from_numpy(wave.T.copy())
    sep = get_separator(args.model, opts, 0, device == 'cpu')
    marks = []
    session = None
    if args.phase in ('continuous', 'pause', 'resume'):
        call_command('migrate', interactive=False, verbosity=0)
        worker = uuid.uuid4()
        rq.recover(worker, rq.worker_profile())
        q = RenderQueue.objects.get()
        if args.phase == 'resume':
            job = RenderJob.objects.get()
            assert job.status == job.PAUSED and job.committed == 1
            rq.control(job.id, 'resume')
            rq.global_action('resume', str(q.generation))
        else:
            track = SourceTrack.objects.create(source_file=SourceFile.objects.create())
            mix = DynamicMix.objects.create(source_track=track, separator=args.model, separator_args=opts)
            rq.enqueue(mix, q, digest(args.signal))
        job = rq.claim(worker, *rq.reserve(worker, 1))
        sep.session = session = Checkpoint(job.attempt)
        session.identity = dict(source=digest(args.signal), model=args.model, policy=vars(sep.performance))
        commit = session.commit

        def timed(result, counter, count):
            if args.phase == 'pause':
                rq.control(job.id, 'pause')
            t = time.perf_counter()
            try:
                commit(result, counter, count)
            finally:
                marks.append((count, time.perf_counter() - t))

        session.commit = timed

    def now():
        if device != 'cpu':
            torch.cuda.synchronize()
        return time.perf_counter()

    start = now()
    model = sep.get_model() if bs else sep.load()
    loaded = now()
    # Benchmark only. Interleave kernels with idle time without changing
    # tensors, model settings, arithmetic order or system power controls.
    from contextlib import nullcontext
    from torch.utils._python_dispatch import TorchDispatchMode

    class Paced(TorchDispatchMode):
        def __torch_dispatch__(self, func, types, args=(), kwargs=None):
            begin = time.monotonic()
            value = func(*args, **(kwargs or {}))
            torch.cuda.synchronize()
            elapsed = time.monotonic() - begin
            if elapsed > .00025:
                time.sleep(min(.45, 2 * elapsed))
            return value

    pace = Paced() if args.cool and device != 'cpu' else nullcontext()
    outputs = {}
    try:
        with pace:
            if bs:
                outputs = sep.demix(wave.numpy(), model)
            else:
                tensors = sep.infer(model, wave, rate, NATIVE)
                outputs = {key: value.numpy() for key, value in tensors.items()}
    except rq.Interrupted:
        if args.phase != 'pause':
            raise
        rq.finish_attempt(job.attempt)
    done = now()
    report = dict(phase=args.phase, load=loaded - start, seconds=done - loaded, commits=marks,
                  profile=vars(sep.performance), cooled=args.cool,
                  stored=sum(p.stat().st_size for p in run.rglob('*.f32')))
    if outputs:
        assert all(data.shape == wave.shape and np.isfinite(data).all() for data in outputs.values())
        report['shape'] = [len(outputs), *wave.shape]
        if args.phase != 'reference':
            starts = session.plan['starts'] if session else [0]
            report['errors'] = metrics(outputs, args.folder / 'reference.npz', starts)
        np.savez(args.folder / (args.phase + '.npz'), **outputs)
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
