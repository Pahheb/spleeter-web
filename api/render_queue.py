"""Transactional render state. Neither HTTP nor a broker message is a worker lease."""
from . import fission as sf
from . import timing
import contextlib
import hashlib
import os
import shutil
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import F, Max
from django.utils import timezone

from .models import DynamicMix, RenderJob as Job, RenderQueue, TaskStatus


class Conflict(Exception):
    pass


class Interrupted(Exception):
    pass


class WorkerLost(Exception):
    pass


class Incompatible(Exception):
    pass


def root():
    return Path(os.getenv('RENDER_CHECKPOINT_DIR') or
                Path(settings.DATABASES['default']['NAME']).parent / 'render-checkpoints')


def sync_directory(path):
    if os.name == 'posix':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def discard(storage):
    shutil.rmtree(Path(settings.MEDIA_ROOT, settings.SEPARATE_DIR, '.render-' + str(storage)), ignore_errors=True)
    shutil.rmtree(root() / str(storage), ignore_errors=True)


def fingerprint(field):
    with field.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def worker_profile(*, probe=False):
    # Allowlist only inference controls. Never copy credentials into a request or database.
    keys = ['STEM_FISSION_PACE', 'STEM_FISSION_DEVICE', 'SEPARATION_DEVICE', 'DEMUCS_SEGMENT_SIZE', 'SELECTIVE_DECODING',
            'BS_ROFORMER_ACCUMULATION_DEVICE', 'BS_ROFORMER_COMPILE', 'DEFORMER_LOW_MEMORY',
            'DEFORMER_LOWMEM_BATCH_SIZE', 'DEFORMER_SLICE_ELEMENTS', 'DEFORMER_SLOTS_PER_DECODE',
            'DEFORMER_ATTENTION_ROWS', 'DEFORMER_MLP_ROWS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS',
            'OPENBLAS_NUM_THREADS', 'ROCM_TUNING_FILE', 'DEMUCS_DEVICE', 'SPLEETER_DEVICE']
    keys += [family + '_' + option for family in ('DEFORMER', 'BS_ROFORMER')
             for option in ('DEVICE', 'PRECISION', 'ATTENTION', 'ROTARY', 'BATCH_SIZE')]
    env = {key: os.getenv(key, '') for key in keys}
    env['SEPARATION_DEVICE'] = env['SEPARATION_DEVICE'] or ('cpu' if settings.CPU_SEPARATION else 'cuda')
    env['SELECTIVE_DECODING'] = env['SELECTIVE_DECODING'] or '1'
    from .job_precision import advertised, worker_choices
    precision = (worker_choices if probe else advertised)(settings.CPU_SEPARATION)
    return dict(env=env, precision=precision, fission=sf.worker_capabilities(),
                cache=bool(os.getenv('NATIVE_CACHE_DIR')))


def uses_accelerator(profile):
    # Auto may select an accelerator, even if a previous attempt ran on CPU.
    return any(value and value != 'cpu' for key, value in profile.get('env', {}).items()
               if key.endswith('_DEVICE') and key != 'BS_ROFORMER_ACCUMULATION_DEVICE')


@contextlib.contextmanager
def locked():
    # The first statement must be a write. SQLite has no SELECT FOR UPDATE.
    with transaction.atomic():
        rows = RenderQueue.objects.filter(pk=1)
        if not rows.update(paused=F('paused')):
            RenderQueue.objects.create()
        yield rows.get()


def enqueue(mix, q, digest):
    kind = 'dynamic' if isinstance(mix, DynamicMix) else 'static'
    spec = dict(version=1, kind=kind, mix=str(mix.pk), separator=mix.separator,
                args=mix.separator_args, bitrate=mix.bitrate, precision=mix.inference_precision,
                parts=None if kind == 'dynamic' else mix.parts(), source=digest,
                profile=q.profile or worker_profile())
    if mix.separator in sf.MODELS:
        spec['fission'] = sf.plan(mix.separator, mix.separator_args, spec['parts'] or mix.parts())
        spec['resolved_precision'] = (spec['profile']['fission'][0] if mix.inference_precision == 'auto'
                                      else mix.inference_precision)
    from .inference_quality import freeze
    freeze(spec)
    rank = (Job.objects.aggregate(Max('rank'))['rank__max'] or 0) + 1
    RenderQueue.objects.filter(pk=q.pk).update(revision=F('revision') + 1)
    return Job.objects.create(rank=rank, source=mix.source_track, specification=spec, **{kind: mix})


def projection(job, status, **updates):
    mix = job.target
    if mix:
        type(mix).objects.filter(pk=mix.pk).update(status=status, **updates)


def suspend(q, reason):
    q.paused = True
    q.generation = uuid.uuid4()
    q.revision += 1
    q.suspended |= reason == 'queue'
    q.recovered |= reason == 'interrupted' and Job.objects.filter(status__in=Job.UNFINISHED).exists()
    q.save()
    Job.objects.filter(status=Job.QUEUED).update(dispatch=None)
    Job.objects.filter(status=Job.RUNNING).update(status=Job.PAUSING, reason=reason,
                                                  updated=timezone.now())


def recover(worker, profile, *, validating=False):
    """Called under exclusive worker ownership, before any message can be consumed."""
    with locked() as q:
        q.worker, q.profile = worker, profile
        q.heartbeat = None if validating else timezone.now()
        q.recovered = False
        Job.objects.filter(status=Job.CANCELLED).update(attempt=None)
        suspend(q, 'interrupted')
        for job in Job.objects.filter(status__in=Job.UNFINISHED):
            if 'profile' not in job.specification:
                job.specification['profile'] = profile
            if job.status in Job.ACTIVE:
                job.status, job.attempt = Job.PAUSED, None
                job.restart_required = not job.resumable
                projection(job, TaskStatus.QUEUED)
            job.save()
        q.paused = bool(q.recovered or q.suspended)
        q.revision += 1
        q.save()


def global_action(action, generation):
    with locked() as q:
        if action == 'pause':
            if not q.suspended:
                suspend(q, 'queue')
            return
        if action != 'resume':
            raise Conflict('Unknown queue action.')
        if not q.paused:
            return
        if str(q.generation) != generation:
            raise Conflict('Queue changed. Refresh before resuming.')
        if not q.heartbeat or q.heartbeat < timezone.now() - timedelta(seconds=20):
            raise Conflict('Waiting for the render worker to finish recovery.')
        if Job.objects.filter(status__in=Job.ACTIVE).exists():
            raise Conflict('Waiting for active renders to pause.')
        q.paused = q.recovered = q.suspended = False
        q.generation = uuid.uuid4()
        q.revision += 1
        q.save()
        Job.objects.filter(status=Job.PAUSED, reason__in=('queue', 'interrupted'),
                           restart_required=False).update(status=Job.QUEUED, reason='', updated=timezone.now())


def cancel(job):
    if job.status == Job.CANCELLED:
        return
    if job.status not in Job.UNFINISHED:
        raise Conflict('Render already finished.')
    mix = job.target
    job.status, job.finished, job.dispatch = Job.CANCELLED, timezone.now(), None
    job.static = job.dynamic = None
    job.save()
    if mix:
        mix.delete()
    job.batches.all().delete()
    RenderQueue.objects.filter(pk=1).update(revision=F('revision') + 1)
    transaction.on_commit(lambda: discard(job.storage))


def control(job_id, action, digest=None):
    with locked() as q:
        job = Job.objects.get(id=job_id)
        if action == 'cancel':
            return cancel(job)
        if action == 'pause' and job.status in Job.UNFINISHED:
            job.status = Job.PAUSING if job.status in Job.ACTIVE else Job.PAUSED
            job.reason, job.dispatch = 'manual', None
        elif action == 'resume' and job.status in (Job.QUEUED, Job.RUNNING):
            return
        elif action == 'resume' and job.status == Job.PAUSED and not job.restart_required:
            job.status, job.reason, job.error = Job.QUEUED, '', ''
        elif action == 'restart' and job.status in (Job.PAUSED, Job.FAILED):
            previous = job.storage
            job.batches.all().delete()
            job.storage = uuid.uuid4()
            job.committed = job.total = 0
            job.execution = {}
            job.elapsed_ms = 0
            job.timing = {}
            job.restart_required = False
            job.status, job.reason, job.error, job.finished = Job.QUEUED, '', '', None
            job.specification.update(source=digest, profile=q.profile or worker_profile())
            spec = job.specification
            if spec['separator'] in sf.MODELS:
                choices = spec['profile'].get('fission', [])
                if not choices:
                    raise Conflict('Enable the Stem Fission worker first.')
                spec['resolved_precision'] = choices[0] if spec['precision'] == 'auto' else spec['precision']
                spec['fission'] = sf.plan(spec['separator'], spec['args'], spec['parts'] or job.target.parts())
            projection(job, TaskStatus.QUEUED, effective_precision='', date_finished=None, error='')
            transaction.on_commit(lambda: discard(previous))
        else:
            raise Conflict('Action unavailable for this render.')
        job.save()
        RenderQueue.objects.filter(pk=q.pk).update(revision=F('revision') + 1)


def reorder(job_ids, revision):
    """Apply an order for every reorderable job using the snapshot revision."""
    with locked() as q:
        if str(q.revision) != str(revision):
            raise Conflict('Queue changed. Refresh before reordering.')
        if not isinstance(job_ids, list):
            raise Conflict('Queue order is invalid.')
        try:
            ordered_ids = [uuid.UUID(str(value)) for value in job_ids]
        except (TypeError, ValueError, AttributeError):
            raise Conflict('Queue order is invalid.')
        if len(set(ordered_ids)) != len(ordered_ids):
            raise Conflict('Queue order is invalid.')
        eligible = list(Job.objects.filter(status__in=(Job.QUEUED, Job.PAUSED)).order_by('rank', 'sequence'))
        if set(ordered_ids) != {job.id for job in eligible}:
            raise Conflict('Queue changed. Refresh before reordering.')
        by_id = {job.id: job for job in eligible}
        ranks = sorted(job.rank for job in eligible)
        for job_id, rank in zip(ordered_ids, ranks):
            job = by_id[job_id]
            job.rank = rank
            if job.status == Job.QUEUED:
                job.dispatch = None
            job.save(update_fields=['rank', 'dispatch'])
        q.revision += 1
        q.save(update_fields=['revision', 'updated'])


def reserve(worker, capacity):
    """At most one unclaimed head. Retry dispatch after loss, using the same token."""
    with locked() as q:
        if not q.heartbeat or q.paused or worker != q.worker or Job.objects.filter(attempt__isnull=False).count() >= capacity:
            return
        job = Job.objects.filter(status=Job.QUEUED).order_by('rank', 'sequence').first()
        if job is None:
            return
        if job.dispatch and job.dispatched > timezone.now() - timedelta(seconds=10):
            return
        job.dispatch = job.dispatch or uuid.uuid4()
        job.dispatched = timezone.now()
        job.save(update_fields=['dispatch', 'dispatched'])
        return [str(job.id), str(q.generation), str(job.dispatch)]


def claim(worker, job_id, generation, token):
    with locked() as q:
        if not worker or worker != q.worker or not q.heartbeat or q.paused or str(q.generation) != generation:
            return
        # A previously paused earlier job can become eligible between reservation and delivery.
        if Job.objects.exclude(attempt=None).count() >= q.profile.get('capacity', 1):
            return
        job = Job.objects.filter(status=Job.QUEUED).order_by('rank', 'sequence').first()
        if not job or str(job.id) != job_id or not job.dispatch or str(job.dispatch) != token:
            return
        job.status, job.attempt, job.dispatch = Job.RUNNING, job.dispatch, None
        job.error = ''
        job.started = job.started or timezone.now()
        job.timing = timing.begin(job, job.attempt)
        job.save()
        RenderQueue.objects.filter(pk=q.pk).update(revision=F('revision') + 1)
        projection(job, TaskStatus.IN_PROGRESS, celery_id=job.attempt)
        return job


def finish_attempt(attempt, error=None, interrupted=False):
    with locked() as q:
        job = Job.objects.filter(attempt=attempt).first()
        if not job:
            return
        if job.status in Job.ACTIVE:
            timing.finish_locked(job, stage_name='paused', persisted_only=interrupted)
        if interrupted and job.status != Job.CANCELLED:
            job.save(update_fields=['elapsed_ms', 'timing'])
            suspend(q, 'interrupted')
            job.refresh_from_db()
        job.attempt = None
        if job.status == Job.CANCELLED:
            transaction.on_commit(lambda: discard(job.storage))
        elif isinstance(error, (Incompatible, OSError)) or job.status == Job.PAUSING:
            job.status = Job.PAUSED
            if error:
                job.reason, job.error = 'attention', str(error)[:600]
            job.restart_required = not job.resumable or isinstance(error, Incompatible)
            projection(job, TaskStatus.QUEUED)
        else:
            job.status, job.finished = Job.FAILED, timezone.now()
            job.error = str(error or 'Inference process failed')[:600]
            projection(job, TaskStatus.ERROR, date_finished=job.finished, error=job.error)
        job.save()
        RenderQueue.objects.filter(pk=q.pk).update(revision=F('revision') + 1)
