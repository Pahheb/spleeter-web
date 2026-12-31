from types import SimpleNamespace
import uuid
from unittest.mock import patch

from django.test import TestCase

from . import render_queue as rq, render_timing as timing
from .models import DynamicMix, RenderJob as Job, RenderQueue, SourceFile, SourceTrack


class RenderTimingTests(TestCase):
    def test_multiple_pauses_and_abandonment_freeze_elapsed(self):
        worker = uuid.uuid4()
        rq.recover(worker, {})
        track = SourceTrack.objects.create(source_file=SourceFile.objects.create())
        job = rq.enqueue(DynamicMix.objects.create(source_track=track, separator='deformer'),
                         RenderQueue.objects.get(), 'test')

        with patch.object(timing.time, 'monotonic_ns', return_value=0) as now:
            active = rq.claim(worker, *rq.reserve(worker, 1))
            for elapsed, clock in [(2000, 2), (5000, 10)]:
                now.return_value = clock * 10**9
                rq.control(job.id, 'pause')
                rq.finish_attempt(active.attempt)
                rq.finish_attempt(active.attempt)
                job.refresh_from_db()
                self.assertEqual(job.active_ms, elapsed)
                now.return_value += 5 * 10**9
                rq.control(job.id, 'resume')
                active = rq.claim(worker, *rq.reserve(worker, 1))

            now.return_value = 19 * 10**9
            timing.sample(active)
            active.save(update_fields=['active_ms'])
            now.return_value = 100 * 10**9
            rq.finish_attempt(active.attempt, interrupted=True)
            rq.recover(uuid.uuid4(), {})
            job.refresh_from_db()
            self.assertEqual(job.active_ms, 9000)
            self.assertNotIn('completed_finalization_ms', job.timing)
            rq.control(job.id, 'restart', digest='test')
            job.refresh_from_db()
            self.assertIsNone(job.active_ms)

    def test_eta_requires_observed_work_and_a_finalization_reference(self):
        job = SimpleNamespace(status=Job.RUNNING, total=20, committed=8, active_ms=12000,
                              timing={'observations': 2, 'ms_per_window': 1200})
        self.assertIsNone(timing.estimate(job))
        job.timing['expected_finalization_ms'] = 4500
        self.assertEqual(timing.estimate(job), 19)
        job.timing['finalizing_ms'] = 11000
        self.assertEqual(timing.estimate(job), 4)
        job.active_ms = 18000
        self.assertIsNone(timing.estimate(job))
        job.status = Job.PAUSED
        self.assertIsNone(timing.estimate(job))

    def test_finalization_estimate_reads_completed_comparable_jobs(self):
        worker = uuid.uuid4()
        rq.recover(worker, {})

        def add():
            track = SourceTrack.objects.create(source_file=SourceFile.objects.create())
            return rq.enqueue(DynamicMix.objects.create(source_track=track, separator='deformer'),
                              RenderQueue.objects.get(), 'test')

        plan = dict(frames=100, batch=1, names=['vocals'])
        past = add()
        past.status = Job.DONE
        past.timing = {'workload': timing.signature(past, plan), 'frames': 80,
                       'completed_finalization_ms': 4000}
        past.save()
        current = add()
        active = rq.claim(worker, *rq.reserve(worker, 1))
        self.assertEqual(active.id, current.id)
        timing.begin(active.attempt, plan, 0)
        current.refresh_from_db()
        self.assertEqual(current.timing['expected_finalization_ms'], 5000)

    def test_phase_completion_only_records_successful_finalization(self):
        job = SimpleNamespace(total=5, active_ms=0, timing={})
        with patch.object(timing.time, 'monotonic_ns', return_value=0) as now:
            timing.start(job)
            job.timing.update(count=0, last_ms=0)
            now.return_value = 2 * 10**9
            timing.sample(job, committed=2)
            now.return_value = 5 * 10**9
            timing.sample(job, committed=5)
            now.return_value = 9 * 10**9
            timing.sample(job)
            self.assertNotIn('completed_finalization_ms', job.timing)
            timing.sample(job, completed=True)
            self.assertEqual(job.timing['completed_finalization_ms'], 4000)
