"""Race reorder, claim, cancellation and another reorder using separate SQLite connections."""
import concurrent.futures
import os
from pathlib import Path
import tempfile
import threading
import uuid

import django
from django.conf import settings


def setup(folder):
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'django_react.settings_docker')
    os.environ['RENDER_CHECKPOINT_DIR'] = str(folder / 'regions')
    settings.DATABASES['default']['NAME'] = str(folder / 'queue.sqlite3')
    settings.MEDIA_ROOT = str(folder / 'media')
    django.setup()


def exercise(folder):
    from django.core.management import call_command
    from django.db import connections
    from api import render_queue as rq
    from api.models import DynamicMix, RenderJob, RenderQueue, SourceFile, SourceTrack

    call_command('migrate', interactive=False, verbosity=0)
    owner = uuid.uuid4()
    rq.recover(owner, {})

    def add():
        track = SourceTrack.objects.create(source_file=SourceFile.objects.create())
        mix = DynamicMix.objects.create(source_track=track, separator='deformer')
        return rq.enqueue(mix, RenderQueue.objects.get(), 'test')

    def current():
        return RenderQueue.objects.get()

    def run_together(commands):
        barrier = threading.Barrier(len(commands))
        results = [None] * len(commands)

        def run(index, command):
            barrier.wait()
            try:
                results[index] = ('ok', command())
            except Exception as exc:
                results[index] = ('error', exc)
            finally:
                connections.close_all()

        with concurrent.futures.ThreadPoolExecutor(len(commands)) as pool:
            futures = [pool.submit(run, i, c) for i, c in enumerate(commands)]
            for future in futures:
                future.result()
        return results

    # Reorder racing claim: either the claim wins the head or the reorder invalidates its token.
    a, b, c = add(), add(), add()
    args = rq.reserve(owner, 1)
    assert args[0] == str(a.id)
    results = run_together([
        lambda: rq.claim(owner, *args),
        lambda: rq.reorder([c.id, b.id, a.id], current().revision),
    ])
    claim_result, reorder_result = results
    claim_won = claim_result[0] == 'ok' and claim_result[1] is not None
    reorder_won = reorder_result[0] == 'ok'
    assert claim_won != reorder_won, results
    if claim_won:
        assert RenderJob.objects.get(id=a.id).status == RenderJob.RUNNING
    else:
        assert rq.claim(owner, *args) is None
        assert list(RenderJob.objects.values_list('id', flat=True)) == [c.id, b.id, a.id]
    for job in RenderJob.objects.all():
        rq.control(job.id, 'cancel')
    for job in RenderJob.objects.filter(attempt__isnull=False):
        rq.finish_attempt(job.attempt)
    connections.close_all()

    # Reorder racing cancellation: cancel always succeeds; reorder either precedes it or conflicts.
    a, b, c = add(), add(), add()
    revision = current().revision
    results = run_together([
        lambda: rq.reorder([c.id, b.id, a.id], revision),
        lambda: rq.control(b.id, 'cancel'),
    ])
    assert results[1][0] == 'ok'
    cancelled = RenderJob.objects.get(id=b.id)
    assert cancelled.status == RenderJob.CANCELLED
    eligible = list(RenderJob.objects.filter(status__in=(RenderJob.QUEUED, RenderJob.PAUSED)))
    assert {job.id for job in eligible} == {a.id, c.id}
    assert len({job.rank for job in eligible}) == 2
    for job in eligible:
        rq.control(job.id, 'cancel')
    connections.close_all()

    # Two reorders of the same snapshot: exactly one wins and the stored order matches it.
    a, b, c = add(), add(), add()
    revision = current().revision
    first = [c.id, a.id, b.id]
    second = [b.id, c.id, a.id]
    results = run_together([
        lambda: rq.reorder(first, revision),
        lambda: rq.reorder(second, revision),
    ])
    successes = [index for index, result in enumerate(results) if result[0] == 'ok']
    conflicts = [index for index, result in enumerate(results)
                 if result[0] == 'error' and isinstance(result[1], rq.Conflict)]
    assert len(successes) == 1 and len(conflicts) == 1, results
    expected = first if successes[0] == 0 else second
    assert list(RenderJob.objects.filter(status__in=(RenderJob.QUEUED, RenderJob.PAUSED))
                .values_list('id', flat=True)) == expected
    print('Reorder races with claim, cancellation and another reorder passed.')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as test:
        setup(Path(test))
        exercise(Path(test))
