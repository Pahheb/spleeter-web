"""Write recovery artifacts with the validated checkout and read them after upgrading."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

from scripts.test_render_recovery import batch, setup


def cache(folder, *, write):
    import torch

    from api import native_cache

    source = folder / 'source'
    if write:
        source.write_bytes(b'baseline cache input')
    samples = torch.ones(2, 24)
    adapter = Path(native_cache.__file__).parent / 'separators' / 'deformer_separator.py'
    key = native_cache.identity(source, samples, 'cpu', 'deformer',
                                {'policy': {'rotary': 'native'}}, [adapter])
    store = native_cache.NativeCache(folder / 'cache', 1024 * 1024)
    if write:
        native_cache.publish(store, key, ['vocals'], 24, {'vocals': samples.numpy()})
    restored = native_cache.lookup(store, key, ['vocals'], 24)
    assert restored is not None
    assert (restored['vocals'] == samples.numpy()).all()


def exercise(baseline, folder):
    script = Path(__file__).resolve()
    # PYTHONPATH selects the validated API without copying or changing either checkout.
    subprocess.run([sys.executable, str(script), '--write', str(folder)], cwd=baseline,
                   env={**os.environ, 'PYTHONPATH': str(baseline)}, check=True)
    setup(folder)
    from django.core.management import call_command
    from api import checkpoints, render_queue as rq
    from api.models import RenderJob, RenderQueue

    call_command('migrate', interactive=False, verbosity=0)
    owner = uuid.uuid4()
    rq.recover(owner, {})
    checkpoints.recover_files()
    previous = RenderJob.objects.get()
    assert previous.committed == 1 and previous.active_ms is None
    assert rq.reserve(owner, 1) is None
    rq.global_action('resume', str(RenderQueue.objects.get().generation))
    resumed = rq.claim(owner, *rq.reserve(owner, 1))
    batch(checkpoints.Checkpoint(resumed.attempt))
    resumed.refresh_from_db()
    assert resumed.committed == 2 and resumed.active_ms >= 0
    cache(folder, write=False)
    print('Baseline checkpoint resumed and baseline native-cache entry reused.')


def write_baseline(folder):
    setup(folder)
    from django.core.management import call_command
    from api import checkpoints, render_queue as rq
    from api.models import DynamicMix, RenderQueue, SourceFile, SourceTrack

    call_command('migrate', interactive=False, verbosity=0)
    owner = uuid.uuid4()
    rq.recover(owner, {})
    track = SourceTrack.objects.create(source_file=SourceFile.objects.create())
    rq.enqueue(DynamicMix.objects.create(source_track=track, separator='deformer'), RenderQueue.objects.get(), 'test')
    job = rq.claim(owner, *rq.reserve(owner, 1))
    batch(checkpoints.Checkpoint(job.attempt))
    cache(folder, write=True)


if __name__ == '__main__':
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'django_react.settings_docker')
    if sys.argv[1] == '--write':
        write_baseline(Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory() as temporary:
            exercise(Path(sys.argv[1]).resolve(), Path(temporary))
