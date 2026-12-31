"""Incremental, immutable overlap-add data with a transactional SQLite manifest."""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import time
import uuid

import numpy as np
from django.utils import timezone

from . import render_queue as rq
from . import timing
from .models import RenderJob as Job
from .native_cache import digest, canonical_identity

LOG = logging.getLogger(__name__)
VERSION = 1
NAME = re.compile(r'[a-f0-9]{32}-[a-f0-9]{64}\.f32')


def fault(point):
    """Test seam for hard crashes, including the boundary after SQLite commit."""


def checked(folder, name, frames, planes):
    path = folder / name
    if (not NAME.fullmatch(name) or path.is_symlink() or not path.is_file()
            or path.stat().st_size != frames * planes * 4 or digest(path) != name[33:-4]):
        raise rq.Incompatible('Checkpoint file missing or damaged. Restore it or explicitly restart.')
    return path


def regions(job, *, previous=None):
    """Return each immutable prefix and only the newest tail, in sample order."""
    plan = job.execution
    if plan.get('version') != VERSION:
        raise rq.Incompatible('Unsupported checkpoint format.')
    position = count = 0
    starts = plan['starts']
    if job.total != len(starts) or not 0 <= job.committed <= job.total:
        raise rq.Incompatible('Inconsistent checkpoint window count.')
    committed = job.committed if previous is None else previous
    rows = job.batches.all()
    if previous is not None:
        rows = rows.filter(next_window__lte=committed)
    for row in rows:
        if count >= committed:
            raise rq.Incompatible('Unexpected checkpoint record.')
        count = min(count + plan['batch'], job.total)
        frontier = starts[count] if count < job.total else plan['frames']
        end = (plan['ends'][count - 1] if 'ends' in plan else
               min(starts[count - 1] + plan['length'], plan['frames']))
        if (row.next_window, row.frontier, row.end) != (count, frontier, end):
            raise rq.Incompatible('Inconsistent checkpoint boundaries.')
        yield row.prefix, position, frontier
        position = frontier
        if count == committed and end > frontier:
            yield row.tail, position, end
    if count != committed:
        raise rq.Incompatible('Missing committed batch record.')


def validate(job, *, previous=None):
    folder = rq.root() / str(job.storage)
    planes = len(job.execution['names']) * job.execution['channels'] + 1
    for name, start, end in regions(job, previous=previous):
        checked(folder, name, end - start, planes)


def recover_progress(job):
    try:
        validate(job)
    except rq.Incompatible:
        # A committed file may have been lost independently of SQLite. The prior
        # tail can only replace the latest batch, never an older damaged prefix.
        plan = job.execution
        if plan.get('version') != VERSION or not 0 < job.committed <= job.total:
            raise
        previous = ((job.committed - 1) // plan['batch']) * plan['batch']
        if not previous:
            raise
        validate(job, previous=previous)
        with rq.locked():
            changed = Job.objects.filter(pk=job.pk, storage=job.storage, committed=job.committed,
                                         status__in=(Job.PAUSED, Job.QUEUED)).update(
                committed=previous, updated=timezone.now(),
                error='Latest batch damaged. Recovered the previous verified checkpoint.')
            if changed:
                job.batches.filter(next_window__gt=previous).delete()


def recover_files():
    """Only invoked by the exclusive scheduler before starting dispatch."""
    for job in Job.objects.filter(status__in=Job.UNFINISHED, committed__gt=0):
        try:
            recover_progress(job)
        except (rq.Incompatible, KeyError, TypeError, IndexError, ValueError, ArithmeticError, OSError) as exc:
            Job.objects.filter(pk=job.pk, storage=job.storage, status__in=Job.UNFINISHED).update(
                status=Job.PAUSED, restart_required=True, error=f'Invalid checkpoint: {exc}'[:600])
    for folder in rq.root().iterdir():
        if not re.fullmatch('[a-f0-9-]{36}', folder.name) or folder.is_symlink():
            continue
        try:
            key = uuid.UUID(folder.name)
        except ValueError:
            continue
        job = Job.objects.filter(storage=key).exclude(status__in=(Job.CANCELLED, Job.DONE)).first()
        if job is None:
            rq.discard(key)
        elif not job.restart_required:
            keep = set(job.batches.values_list('prefix', flat=True))
            keep.update(job.batches.order_by('-next_window').values_list('tail', flat=True)[:2])
            for path in folder.iterdir():
                if path.name not in keep and (NAME.fullmatch(path.name) or path.suffix == '.part'):
                    path.unlink(missing_ok=True)


class Checkpoint:
    def __init__(self, attempt):
        self.attempt = attempt
        self.job = Job.objects.get(attempt=attempt)
        self.folder = rq.root() / str(self.job.storage)
        self.identity = {}
        self.state = {}

    def verify(self):
        self.boundary()
        spec = self.job.specification
        self.identity['render'] = {k: spec[k] for k in ('kind', 'separator', 'args', 'parts', 'precision', 'bitrate')}
        if spec.get('quality'):
            self.identity['quality'] = spec['quality']
        if spec.get('source') and self.identity.get('source', spec['source']) != spec['source']:
            raise rq.Incompatible('Source audio changed. Restore it or explicitly restart.')
        if self.job.committed and not self.job.execution:
            raise rq.Incompatible('Missing checkpoint metadata. Restore it or explicitly restart.')
        if self.job.execution and self.job.execution.get('version') != VERSION:
            raise rq.Incompatible('Unsupported checkpoint format.')
        recorded_identity = canonical_identity(self.job.execution.get('identity')) if self.job.execution else None
        current_identity = canonical_identity(self.identity)
        if recorded_identity is not None and recorded_identity != current_identity:
            raise rq.Incompatible('Source, weights or execution settings changed. Restore them or restart.')

    def boundary(self):
        if not Job.objects.filter(pk=self.job.pk, attempt=self.attempt, status=Job.RUNNING).exists():
            raise rq.Interrupted()

    def begin(self, result, counter, **plan):
        """Restore without replaying weighted additions or changing their rounding."""
        self.initialize(frames=result.shape[-1], channels=result.shape[-2], **plan)
        return self.restore(result, counter)

    def initialize(self, **plan):
        self.verify()
        job = self.job
        plan.update(version=VERSION,
                    identity=self.identity)
        # Freeze the same values the JSON manifest will return in a fresh process.
        plan = json.loads(json.dumps(plan, allow_nan=False))
        self.plan = plan
        self.planes = len(plan['names']) * plan['channels'] + 1
        if (job.execution and
                canonical_identity(job.execution) != canonical_identity(plan)):
            normalized_execution = canonical_identity(job.execution)
            changed = ', '.join(k for k in plan if canonical_identity(plan[k]) != normalized_execution.get(k))
            raise rq.Incompatible('Incompatible checkpoint (' + changed + '). Restore settings or restart.')
        self.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        rq.sync_directory(self.folder.parent)
        if not job.execution:
            self.space(plan['frames'])
            if not Job.objects.filter(pk=job.pk, attempt=self.attempt, status=Job.RUNNING).update(
                    execution=plan, total=len(plan['starts'])):
                raise rq.Interrupted()
            job.execution, job.total = plan, len(plan['starts'])
        timing.stage(self.attempt, 'inferring')
        # Demucs shifts and ensemble members occupy adjacent, disjoint sample ranges.
        # Keep only one stream in RAM, even for four shifts of a four-member bag.
        self.saved_regions = list(regions(job))

    def restore(self, result, counter, origin=0):
        job = self.job
        for name, start, end in self.saved_regions:
            if end <= origin or start >= origin + result.shape[-1]:
                continue
            start, end = start - origin, end - origin
            if not 0 <= start < end <= result.shape[-1]:
                raise rq.Incompatible('Invalid checkpoint stream boundary.')
            self.boundary()
            path = checked(self.folder, name, end - start, self.planes)
            data = np.memmap(path, mode='c', dtype='<f4', shape=(self.planes, end - start))
            import torch
            result[..., start:end].copy_(torch.from_numpy(data[:-1]).view_as(result[..., start:end]))
            counter[start:end].copy_(torch.from_numpy(data[-1]))
        last = job.batches.last()
        if last:
            self.state = last.state
        return job.committed

    def space(self, frames):
        if shutil.disk_usage(self.folder).free < frames * self.planes * 4 + 16 * 1024**2:
            raise OSError('Insufficient checkpoint space. Free disk space and resume.')

    def write(self, result, counter, start, end):
        if start == end:
            return ''
        stem = uuid.uuid4().hex
        path = self.folder / (stem + '.part')
        sha = hashlib.sha256()
        with path.open('xb') as handle:
            for tensor in (result[..., start:end], counter[start:end]):
                data = tensor.detach().cpu().contiguous().numpy()
                if data.dtype != np.dtype('<f4') or not np.isfinite(data).all():
                    raise RuntimeError('Invalid FP32 checkpoint samples')
                raw = memoryview(data).cast('B')
                sha.update(raw)
                handle.write(raw)
                fault('write')
            handle.flush()
            os.fsync(handle.fileno())
            fault('file-sync')
        name = f'{stem}-{sha.hexdigest()}.f32'
        path.rename(self.folder / name)
        fault('rename')
        return name

    def commit(self, result, counter, next_window, origin=0):
        started = time.monotonic()
        job, p = self.job, self.plan
        if next_window != min(job.committed + p['batch'], job.total):
            raise RuntimeError('Unexpected inference batch order')
        start = p['starts'][job.committed]
        frontier = p['starts'][next_window] if next_window < job.total else p['frames']
        end = (p['ends'][next_window - 1] if 'ends' in p else
               min(p['starts'][next_window - 1] + p['length'], p['frames']))
        if not origin <= start <= frontier <= end <= origin + result.shape[-1]:
            raise rq.Incompatible('Invalid checkpoint range.')
        self.space(end - start)
        prefix = self.write(result, counter, start - origin, frontier - origin)
        tail = self.write(result, counter, frontier - origin, end - origin)
        rq.sync_directory(self.folder)
        fault('directory-sync')
        with rq.locked():
            if not Job.objects.filter(pk=job.pk, attempt=self.attempt, status__in=Job.ACTIVE,
                                      committed=job.committed).update(committed=next_window, updated=timezone.now()):
                raise rq.Interrupted()
            job.batches.create(next_window=next_window, frontier=frontier, end=end,
                               prefix=prefix, tail=tail, state=self.state)
            fault('manifest')
        fault('committed')
        job.committed = next_window
        timing.progress(self.attempt, next_window, job.total)
        for stale in job.batches.order_by('-next_window').values_list('tail', flat=True)[2:3]:
            if stale and NAME.fullmatch(stale):
                (self.folder / stale).unlink(missing_ok=True)
        LOG.info('Checkpoint windows=%s/%s bytes=%s seconds=%.4f', next_window, job.total,
                 (end - start) * self.planes * 4, time.monotonic() - started)
        self.boundary()
