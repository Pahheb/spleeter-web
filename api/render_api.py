"""Public render state deliberately excludes filenames, environment and worker tokens."""
from . import fission as sf
from datetime import timedelta

from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from rest_framework.views import APIView

from . import render_queue as rq, render_timing
from .models import RenderJob as Job, RenderQueue


def summary(job):
    actions = []
    if job.status in Job.UNFINISHED:
        if job.status in (Job.QUEUED, Job.RUNNING):
            actions.append('pause')
        if job.status == Job.PAUSED:
            actions.append('restart' if job.restart_required else 'resume')
        actions.append('cancel')
    elif job.status == Job.FAILED:
        actions.append('restart')
    spec = job.specification
    progress = 100 if job.status == Job.DONE else min(99, 100 * job.committed // max(1, job.total))
    return dict(id=job.id, sequence=job.sequence, mix=spec['mix'], kind=spec['kind'],
                separator=spec['separator'], source=job.source_id, status=job.status,
                reason=job.reason, error=job.error, restart_required=job.restart_required,
                resumable=job.resumable, progress=progress, committed=job.committed, total=job.total,
                elapsed_seconds=job.active_ms // 1000 if job.active_ms is not None else None,
                remaining_seconds=render_timing.estimate(job),
                actions=actions, created=job.created, updated=job.updated, finished=job.finished)


@transaction.atomic
def snapshot():
    q = RenderQueue.objects.get(pk=1)
    jobs = list(rq.ordered(Job.objects.filter(status__in=Job.UNFINISHED)))
    history = Job.objects.exclude(status__in=Job.UNFINISHED).order_by('-finished')[:30]
    return JsonResponse(dict(paused=q.paused, recovered=q.recovered, generation=q.generation,
                             online=bool(q.heartbeat and q.heartbeat > timezone.now() - timedelta(seconds=20)),
                             order_revision=rq.order_revision(q, rq.waiting(jobs)),
                             jobs=[summary(j) for j in jobs], history=[summary(j) for j in history]))


class QueueView(APIView):
    def get(self, request, **kwargs):
        return snapshot()

    def post(self, request, action=None, id=None):
        try:
            if id:
                digest = None
                if action == 'restart':
                    job = Job.objects.get(id=id)
                    spec = job.specification
                    digest = rq.fingerprint(sf.source_file(job.source, spec['separator'], spec['args']))
                rq.control(id, action, digest)
            elif action == 'reorder':
                rq.reorder(request.data.get('ids'), request.data.get('order_revision'))
            else:
                rq.global_action(action, request.data.get('generation'))
        except Job.DoesNotExist:
            return JsonResponse({'error': 'Render no longer exists.'}, status=404)
        except (rq.Conflict, OSError, ValueError) as exc:
            return JsonResponse({'error': str(exc)}, status=409)
        return snapshot()
