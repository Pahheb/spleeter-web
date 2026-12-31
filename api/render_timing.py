"""Measure live attempts with the host's monotonic clock. Recovery never samples."""
import contextlib
import hashlib
import json
import logging
import statistics
import threading
import time

from django.db import connections, OperationalError

from . import render_queue as rq
from .models import RenderJob as Job

LOG = logging.getLogger(__name__)
INTERVAL = 5


def start(job):
    job.active_ms = job.active_ms or 0
    job.timing = {'started_ns': time.monotonic_ns(), 'base_ms': job.active_ms}


def sample(job, *, committed=None, completed=False):
    data = job.timing
    if 'started_ns' not in data:
        return
    elapsed = (time.monotonic_ns() - data['started_ns']) // 1_000_000
    job.active_ms = max(job.active_ms, data['base_ms'] + elapsed)
    if committed is not None and 'count' in data and committed > data['count']:
        units = committed - data['count']
        duration = job.active_ms - data['last_ms']
        if duration > 0:
            rate = duration / units
            previous = data.get('ms_per_window', rate)
            data['ms_per_window'] = 0.3 * rate + 0.7 * previous
            data['observations'] = data.get('observations', 0) + 1
        data.update(count=committed, last_ms=job.active_ms)
        if committed == job.total:
            data['finalizing_ms'] = job.active_ms
    if completed and 'finalizing_ms' in data:
        data['completed_finalization_ms'] = job.active_ms - data['finalizing_ms']


def signature(job, plan):
    # Finalization costs depend on the audio and output shape, rather than random shift offsets.
    geometry = {key: plan.get(key) for key in ('names', 'rate', 'channels', 'batch')}
    if 'streams' in plan:
        geometry['streams'] = [(stream['member'], stream['shift'], stream['length'])
                               for stream in plan['streams']]
    geometry['cached_parts'] = sorted(plan.get('pins', {}))
    spec = {key: job.specification.get(key) for key in
            ('kind', 'separator', 'args', 'bitrate', 'precision', 'parts', 'profile', 'fission')}
    content = json.dumps([spec, geometry], sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(content.encode()).hexdigest()


def begin(attempt, plan, committed):
    with rq.locked():
        job = Job.objects.filter(attempt=attempt, status=Job.RUNNING).first()
        if job is None or 'started_ns' not in job.timing:
            return
        workload = signature(job, plan)
        frames = plan.get('input_frames', plan.get('samples', plan['frames']))
        history = Job.objects.filter(
            status=Job.DONE, timing__workload=workload,
            timing__completed_finalization_ms__isnull=False,
        ).order_by('-finished').values_list('timing', flat=True)[:12]
        durations = [item['completed_finalization_ms'] * frames / item['frames'] for item in history
                     if frames / 2 <= item['frames'] <= frames * 2 and item['frames'] > 0]
        sample(job)
        job.timing.update(workload=workload, frames=frames, count=committed, last_ms=job.active_ms)
        if committed == job.total:
            job.timing['finalizing_ms'] = job.active_ms
        if durations:
            job.timing['expected_finalization_ms'] = statistics.median(durations)
        job.save(update_fields=['active_ms', 'timing'])


def estimate(job):
    data = job.timing
    finalization = data.get('expected_finalization_ms')
    if job.status != Job.RUNNING or finalization is None:
        return None
    if 'finalizing_ms' in data:
        remaining = finalization - (job.active_ms - data['finalizing_ms'])
    elif data.get('observations', 0) >= 2 and job.committed < job.total:
        remaining = (job.total - job.committed) * data['ms_per_window'] + finalization
    else:
        return None
    return max(1, round(remaining / 1000)) if remaining > 0 else None


@contextlib.contextmanager
def sampling(attempt):
    stop = threading.Event()

    def run():
        try:
            while not stop.wait(INTERVAL):
                try:
                    with rq.locked():
                        job = Job.objects.filter(attempt=attempt, status__in=Job.ACTIVE).first()
                        if not job:
                            return
                        sample(job)
                        job.save(update_fields=['active_ms'])
                except OperationalError:
                    LOG.warning('Could not sample render time. Retrying at the next interval.')
        finally:
            connections.close_all()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
