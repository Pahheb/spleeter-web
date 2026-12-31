"""Destructive fault injection confined to a fresh temporary database and private files."""
import concurrent.futures
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

import django
from django.conf import settings


def setup(folder):
    os.environ['RENDER_CHECKPOINT_DIR'] = str(folder / 'regions')
    settings.DATABASES['default']['NAME'] = str(folder / 'queue.sqlite3')
    settings.MEDIA_ROOT = str(folder / 'media')
    django.setup()


def batch(session, point=None):
    import torch
    from api import checkpoints
    result = torch.zeros(2, 2, 24)
    norm = torch.zeros(24)
    starts = [0, 4, 8, 12, 16]
    index = session.begin(result, norm, names=['a', 'b'], starts=starts, length=8, batch=1)
    if point:
        def crash(stage):
            if stage == point:
                os._exit(79)
        checkpoints.fault = crash
    expected = torch.zeros_like(norm)
    for offset in starts[:index]:
        expected[offset:offset + 8] += 1
    assert torch.equal(expected, norm) and torch.equal(result, expected.expand_as(result))
    start = starts[index]
    result[..., start:start + 8] += 1
    norm[start:start + 8] += 1
    session.commit(result, norm, index + 1)


def exercise(folder):
    from django.core.management import call_command
    from django.db import connections
    from api import checkpoints, render_queue as rq
    from api.models import RenderJob, RenderQueue, SourceTrack, SourceFile, DynamicMix

    call_command('migrate', interactive=False, verbosity=0)
    owner = uuid.uuid4()
    rq.recover(owner, {})
    track = SourceTrack.objects.create(source_file=SourceFile.objects.create())
    job = rq.enqueue(DynamicMix.objects.create(source_track=track, separator='deformer'), RenderQueue.objects.get(), 'test')

    def race(command):
        def run(_):
            try:
                return command()
            finally:
                connections.close_all()
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            return list(pool.map(run, range(16)))

    args = rq.reserve(owner, 1)
    winners = [j for j in race(lambda: rq.claim(owner, *args)) if j]
    assert len(winners) == 1
    job = winners[0]
    batch(checkpoints.Checkpoint(job.attempt))
    for point in ['write', 'file-sync', 'rename', 'directory-sync', 'manifest', 'committed']:
        connections.close_all()
        result = subprocess.run([sys.executable, '-m', 'scripts.test_render_recovery',
                                 str(folder), str(job.attempt), point])
        assert result.returncode == 79, result.returncode
        owner = uuid.uuid4()
        rq.recover(owner, {})
        checkpoints.recover_files()
        job.refresh_from_db()
        assert job.committed == (2 if point == 'committed' else 1)
        assert not job.restart_required and job.reason == 'interrupted'
        assert rq.reserve(owner, 1) is None
        rq.global_action('resume', str(RenderQueue.objects.get().generation))
        job = rq.claim(owner, *rq.reserve(owner, 1))
        print('Recovered', point, 'at window', job.committed, flush=True)
    batch(checkpoints.Checkpoint(job.attempt))
    race(lambda: rq.control(job.id, 'pause'))
    rq.finish_attempt(job.attempt)
    race(lambda: rq.control(job.id, 'resume'))
    assert RenderJob.objects.get().status == RenderJob.QUEUED
    race(lambda: rq.control(job.id, 'cancel'))
    assert RenderJob.objects.get().status == RenderJob.CANCELLED
    assert not (rq.root() / str(job.storage)).exists()
    print('Single owner, concurrent controls and checkpoint cleanup passed.')
    exercise_reorder_races(owner)


def exercise_reorder_races(owner):
    from django.db import connections
    from api import render_queue as rq
    from api.models import RenderJob, RenderQueue, SourceTrack, SourceFile, DynamicMix
    from threading import Barrier

    def add():
        track = SourceTrack.objects.create(source_file=SourceFile.objects.create())
        mix = DynamicMix.objects.create(source_track=track, separator='deformer')
        return rq.enqueue(mix, RenderQueue.objects.get(), 'test')

    def revision():
        rows = list(rq.ordered(RenderJob.objects.filter(status__in=(RenderJob.QUEUED, RenderJob.PAUSED))))
        return rq.order_revision(RenderQueue.objects.get(), rows)

    def race(*commands):
        ready = Barrier(len(commands))
        def run(command):
            try:
                ready.wait()
                return command()
            except rq.Conflict:
                return False
            finally:
                connections.close_all()
        with concurrent.futures.ThreadPoolExecutor(len(commands)) as pool:
            return list(pool.map(run, commands))

    a, b, c = add(), add(), add()
    args, original = rq.reserve(owner, 1), revision()
    moved, claimed = race(lambda: rq.reorder([str(b.id), str(c.id), str(a.id)], original),
                          lambda: rq.claim(owner, *args))
    if moved is False:
        assert claimed.id == a.id
        rq.finish_attempt(claimed.attempt)
        a = add()
    else:
        assert claimed is None
        assert rq.reserve(owner, 1)[0] == str(b.id)
    original = revision()
    first, second = race(lambda: rq.reorder([str(c.id), str(a.id), str(b.id)], original),
                         lambda: rq.reorder([str(c.id), str(b.id), str(a.id)], original))
    assert (first is False) != (second is False)
    original = revision()
    race(lambda: rq.reorder([str(a.id), str(b.id), str(c.id)], original),
         lambda: rq.control(b.id, 'cancel'))
    assert RenderJob.objects.get(id=b.id).status == RenderJob.CANCELLED
    assert {job.id for job in RenderJob.objects.filter(status=RenderJob.QUEUED)} == {a.id, c.id}
    print('Concurrent reorder, cancellation and claim checks passed.')


if __name__ == '__main__':
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'django_react.settings_docker')
    if len(sys.argv) > 1:
        folder = Path(sys.argv[1])
        assert (folder / 'fault-test').is_file()
        setup(folder)
        from api.checkpoints import Checkpoint
        batch(Checkpoint(sys.argv[2]), sys.argv[3])
    else:
        with tempfile.TemporaryDirectory() as test:
            folder = Path(test)
            (folder / 'fault-test').touch()
            setup(folder)
            exercise(folder)
