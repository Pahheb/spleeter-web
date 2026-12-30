"""One coordinator per library. Only the slow worker participates."""
import contextlib
import logging
import threading
import time
import uuid

from celery import bootsteps, signals
from django.db import close_old_connections, connections, OperationalError
from django.utils import timezone

LOG = logging.getLogger(__name__)
session = None
stopping = threading.Event()


@signals.worker_init.connect
def initialize(sender, **kwargs):
    # Set before the pool forks. No worker credential is accepted from a message.
    global session
    if 'slow_queue' in sender.app.amqp.queues.consume_from:
        session = uuid.uuid4()
        stopping.clear()


@signals.worker_shutting_down.connect
def shutdown(**kwargs):
    stopping.set()


@contextlib.contextmanager
def lock(name):
    from .render_queue import root
    from filelock import FileLock, Timeout
    folder = root() / 'locks'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    guard = FileLock(folder / name)
    try:
        guard.acquire(timeout=0)
    except Timeout:
        yield False
        return
    try:
        yield True
    finally:
        guard.release()


def reconcile(capacity):
    from . import render_queue as rq
    from .models import RenderJob as Job, RenderQueue
    from .tasks import render
    close_old_connections()
    # An attempt owns its lock from before the claim through its last write.
    # A missing lock covers abrupt pool loss even without a Celery event.
    for attempt in Job.objects.exclude(attempt=None).values_list('attempt', flat=True):
        with lock(str(attempt)) as abandoned:
            if abandoned:
                rq.finish_attempt(attempt, interrupted=True)
    if not RenderQueue.objects.filter(pk=1, worker=session, paused=False).exists():
        return
    if Job.objects.filter(status=Job.QUEUED).exists():
        args = rq.reserve(session, capacity)
        if args:
            render.apply_async(args=args, task_id=args[-1], queue='slow_queue', retry=False)


def coordinate(capacity):
    from .models import RenderQueue
    from .render_queue import suspend, locked
    heartbeat = 0
    try:
        while not stopping.wait(0.5):
            try:
                if time.monotonic() >= heartbeat:
                    RenderQueue.objects.filter(pk=1, worker=session).update(heartbeat=timezone.now())
                    heartbeat = time.monotonic() + 5
                reconcile(capacity)
            except Exception:
                LOG.exception('Could not reconcile render queue. Will retry.')
                stopping.wait(2)
    finally:
        try:
            with locked() as q:
                if q.worker == session:
                    suspend(q, 'interrupted')
                    q.heartbeat = None
                    q.save()
        finally:
            connections.close_all()


class Coordinator(bootsteps.StartStopStep):
    requires = {'celery.worker.components:Pool'}

    def include_if(self, worker):
        return session is not None

    def start(self, worker):
        from . import render_queue as rq
        from .models import RenderJob as Job
        self.owner = lock('coordinator')
        if not self.owner.__enter__():
            raise RuntimeError('Another slow worker owns this render queue')
        for retry in range(120):
            try:
                Job.objects.exists()
                break
            except OperationalError:
                if retry == 119:
                    raise
                time.sleep(1)
        profile = rq.worker_profile()
        # Guard the entire device, including auto placement. Pure CPU deployments
        # can retain their configured parallelism.
        devices = [v for k, v in profile['env'].items() if k.endswith('_DEVICE')
                   and k != 'BS_ROFORMER_ACCUMULATION_DEVICE' and v]
        capacity = worker.concurrency if all(d == 'cpu' for d in devices) else 1
        profile['capacity'] = capacity
        rq.recover(session, profile)
        from .checkpoints import recover_files
        recover_files()
        connections.close_all()
        self.thread = threading.Thread(target=coordinate, args=(capacity,), daemon=True)
        self.thread.start()
        LOG.info('Render worker recovered, capacity=%s', capacity)

    def stop(self, worker):
        stopping.set()
        if hasattr(self, 'thread'):
            self.thread.join(timeout=5)
            self.owner.__exit__(None, None, None)
