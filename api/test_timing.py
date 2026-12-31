import uuid
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import TestCase

from . import render_queue as rq
from . import timing
from .models import DynamicMix, RenderJob as Job, RenderQueue, SourceFile, SourceTrack


class Clock:
    def __init__(self, value=100.0):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class TimingTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict('os.environ', RENDER_CHECKPOINT_DIR=directory.name)
        env.start()
        self.addCleanup(env.stop)
        self.clock = Clock()
        clock = patch('api.timing.now', new=self.clock)
        clock.start()
        self.addCleanup(clock.stop)
        self.worker = uuid.uuid4()
        rq.recover(self.worker, rq.worker_profile())

    def add(self, separator='deformer'):
        track = SourceTrack.objects.create(source_file=SourceFile.objects.create())
        mix = DynamicMix.objects.create(source_track=track, separator=separator)
        return rq.enqueue(mix, RenderQueue.objects.get(), 'test')

    def test_claim_stage_progress_pause_resume_and_restart(self):
        job = self.add()
        args = rq.reserve(self.worker, 1)
        active = rq.claim(self.worker, *args)
        attempt = active.attempt
        self.assertEqual(active.status, Job.RUNNING)
        self.assertEqual(active.elapsed_ms, 0)
        self.assertEqual(active.timing['stage'], 'preparing')
        self.assertIn('anchor', active.timing)

        plan = dict(version=1, batch=1, starts=[0, 100, 200], ends=[100, 200, 300],
                    frames=300, length=100, names=['a'], channels=2)
        Job.objects.filter(pk=job.pk).update(execution=plan, total=3)
        self.clock.advance(3)
        timing.stage(attempt, 'loading')
        self.assertEqual(Job.objects.get(pk=job.pk).elapsed_ms, 3000)
        self.clock.advance(2)
        timing.stage(attempt, 'inferring')
        self.clock.advance(2)
        Job.objects.filter(pk=job.pk).update(committed=1)
        timing.progress(attempt, 1, 3)
        current = Job.objects.get(pk=job.pk)
        self.assertEqual(current.elapsed_ms, 7000)
        self.assertEqual(current.timing['stage'], 'inferring')
        self.assertEqual(current.timing['stage_ms']['loading'], 2000)
        estimate = timing.estimate(current)
        self.assertEqual(estimate['eta_state'], 'stage_estimated')
        self.assertEqual(estimate['eta_scope'], 'stage')
        self.assertAlmostEqual(estimate['eta_seconds'], 4.0, places=3)

        # A stale attempt, or a non-active status, cannot write.
        timing.stage(uuid.uuid4(), 'encoding')
        Job.objects.filter(pk=job.pk).update(status=Job.PAUSED)
        self.assertIsNone(timing.stage(attempt, 'encoding'))
        self.assertEqual(Job.objects.get(pk=job.pk).elapsed_ms, 7000)
        Job.objects.filter(pk=job.pk).update(status=Job.RUNNING)

        # Cooperative pause counts to the safe stop, then elapsed is fixed.
        rq.control(job.id, 'pause')
        self.clock.advance(1)
        rq.finish_attempt(attempt)
        paused = Job.objects.get(pk=job.pk)
        self.assertEqual(paused.status, Job.PAUSED)
        self.assertEqual(paused.elapsed_ms, 8000)
        self.assertEqual(paused.timing['stage'], 'paused')
        self.assertTrue(paused.timing['finalized'])
        self.clock.advance(30)
        self.assertEqual(timing.estimate(paused)['elapsed_ms'], 8000)
        self.assertEqual(timing.estimate(paused)['eta_state'], 'unavailable')

        # Explicit restart clears measured timing.
        rq.control(job.id, 'restart', 'test')
        restarted = Job.objects.get(pk=job.pk)
        self.assertEqual((restarted.elapsed_ms, restarted.timing), (0, {}))

    def test_resume_continues_and_hard_loss_keeps_last_sample(self):
        job = self.add()
        active = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        Job.objects.filter(pk=job.pk).update(total=2)
        self.clock.advance(4)
        timing.progress(active.attempt, 1, 2)
        rq.control(job.id, 'pause')
        self.clock.advance(1)
        rq.finish_attempt(active.attempt)
        self.assertEqual(Job.objects.get(pk=job.pk).elapsed_ms, 5000)

        rq.control(job.id, 'resume')
        resumed = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        self.assertNotEqual(resumed.attempt, active.attempt)
        self.clock.advance(2)
        timing.stage(resumed.attempt, 'loading')
        self.assertEqual(Job.objects.get(pk=job.pk).elapsed_ms, 7000)

        # Simulated hard loss: recovery uses the last persisted sample only.
        self.clock.advance(50)
        old_clock = self.clock
        new_worker = uuid.uuid4()
        rq.recover(new_worker, rq.worker_profile())
        self.clock.advance(100)
        recovered = Job.objects.get(pk=job.pk)
        self.assertEqual(recovered.status, Job.PAUSED)
        self.assertEqual(recovered.elapsed_ms, 7000)
        self.assertEqual(timing.estimate(recovered)['elapsed_ms'], 7000)
        self.assertGreater(old_clock.value, self.clock.value - 100)

    def test_abandoned_attempt_freezes_at_last_durable_elapsed_sample(self):
        job = self.add()
        active = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        self.clock.advance(5)
        timing.touch(active.attempt)
        self.assertEqual(Job.objects.get(pk=job.pk).elapsed_ms, 5000)

        # A stale API read must not extrapolate the old worker's monotonic anchor.
        self.clock.advance(90)
        stale = Job.objects.get(pk=job.pk)
        self.assertEqual(timing.estimate(stale)['elapsed_ms'], 5000)

        # Coordinator reconciliation takes the abandoned attempt lock and only
        # has the durable high-water mark available.
        rq.finish_attempt(active.attempt, interrupted=True)
        paused = Job.objects.get(pk=job.pk)
        self.assertEqual(paused.status, Job.PAUSED)
        self.assertEqual(paused.elapsed_ms, 5000)
        self.assertEqual(paused.timing['elapsed_ms'], 5000)
        self.assertIsNone(paused.timing['anchor'])

        # A reboot may reset CLOCK_MONOTONIC; a persisted stale anchor is not
        # used by API projection or carried into the recovered state.
        with patch('api.timing.now', return_value=1.0):
            estimate = timing.estimate(paused)
        self.assertEqual(estimate['elapsed_ms'], 5000)

    def test_cache_full_and_partial_estimator_evidence(self):
        job = self.add('stem_fission_large')
        attempt = uuid.uuid4()
        job.attempt, job.status, job.total, job.committed = attempt, Job.RUNNING, 4, 2
        job.specification.update(kind='dynamic')
        state = dict(attempt=str(attempt), anchor=0.0, base_ms=0, stage='inferring',
                     cache={'required': 3, 'missing': 2},
                     samples=[{'ms': 2000, 'p': 0.0, 'stage': 'inferring'},
                              {'ms': 7000, 'p': 0.5, 'stage': 'inferring'}])
        job.timing = state
        job.elapsed_ms = 7000
        with patch('api.timing.now', return_value=7.0):
            estimate = timing.estimate(job)
        self.assertEqual(estimate['eta_state'], 'stage_estimated')
        self.assertEqual(estimate['eta_scope'], 'stage')
        self.assertAlmostEqual(estimate['eta_seconds'], 5.0, places=2)

        full = dict(attempt=str(attempt), anchor=6.0, base_ms=6000, stage='encoding',
                    inference_done=True, elapsed_ms=6000)
        job.timing = full
        job.elapsed_ms = 6000
        with patch('api.timing.now', return_value=7.0):
            estimate = timing.estimate(job)
        self.assertEqual(estimate['eta_state'], 'calculating')
        self.assertEqual(estimate['elapsed_ms'], 6000)

        # Encoding progress provides its own smoothed estimate.
        full = dict(attempt=str(attempt), anchor=11.0, base_ms=11000, stage='encoding',
                    inference_done=True, elapsed_ms=11000,
                    stage_progress={'done': 1, 'total': 4},
                    samples=[{'ms': 8000, 'p': 0.0, 'stage': 'encoding'},
                             {'ms': 12000, 'p': 0.25, 'stage': 'encoding'}])
        job.timing = full
        job.elapsed_ms = 12000
        with patch('api.timing.now', return_value=12.0):
            estimate = timing.estimate(job)
        self.assertEqual(estimate['eta_state'], 'stage_estimated')
        self.assertEqual(estimate['eta_scope'], 'stage')
        self.assertAlmostEqual(estimate['eta_seconds'], 12.0, places=2)

    def test_estimator_refinement_demucs_and_finalization(self):
        attempt = uuid.uuid4()
        job = self.add('stem_fission_large')
        job.attempt, job.status, job.total, job.committed = attempt, Job.RUNNING, 4, 1
        job.timing = dict(attempt=str(attempt), anchor=9.0, base_ms=9000, stage='inferring',
                          partial={'window': 1, 'fraction': 0.5},
                          samples=[{'ms': 0, 'p': 0.0, 'stage': 'inferring'},
                                   {'ms': 10000, 'p': 0.375, 'stage': 'inferring'}])
        job.elapsed_ms = 10000
        with patch('api.timing.now', return_value=10.0):
            estimate = timing.estimate(job)
        self.assertAlmostEqual(estimate['progress_fraction'], 0.375, places=4)
        self.assertAlmostEqual(estimate['eta_seconds'], (0.75 / (0.375 / 10.0)), places=2)
        self.assertEqual(estimate['eta_state'], 'stage_estimated')

        demucs = self.add('htdemucs')
        demucs.attempt, demucs.status = attempt, Job.RUNNING
        demucs.total, demucs.committed = 24, 6  # 2 members * 3 shifts * 4 segments
        demucs.timing = dict(attempt=str(attempt), anchor=19.0, base_ms=19000, stage='inferring',
                             samples=[{'ms': 0, 'p': 0.0, 'stage': 'inferring'},
                                      {'ms': 20000, 'p': 0.25, 'stage': 'inferring'}])
        demucs.elapsed_ms = 20000
        with patch('api.timing.now', return_value=20.0):
            estimate = timing.estimate(demucs)
        self.assertAlmostEqual(estimate['eta_seconds'], 60.0, places=2)
        self.assertEqual(estimate['eta_state'], 'stage_estimated')

        demucs.timing = dict(attempt=str(attempt), anchor=4.0, base_ms=4000, stage='publishing')
        demucs.elapsed_ms = 4000
        with patch('api.timing.now', return_value=5.0):
            estimate = timing.estimate(demucs)
        self.assertEqual(estimate['eta_state'], 'calculating')
        self.assertIsNone(estimate['eta_seconds'])
        self.assertEqual(estimate['elapsed_ms'], 4000)

        legacy = self.add()
        legacy.status = Job.QUEUED
        legacy.elapsed_ms = 0
        legacy.timing = {}
        self.assertEqual(timing.estimate(legacy)['eta_state'], 'unavailable')

    def test_http_summary_exposes_timing_and_touch_is_throttled(self):
        job = self.add()
        active = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        self.clock.advance(2)
        self.assertIsNotNone(timing.touch(active.attempt))
        self.clock.advance(1)
        self.assertIsNone(timing.touch(active.attempt))
        self.clock.advance(2)
        self.assertIsNotNone(timing.touch(active.attempt))
        response = self.client.get('/api/render-queue/')
        self.assertEqual(response.status_code, 200)
        summary = response.json()['jobs'][0]
        self.assertIn('timing', summary)
        self.assertEqual(summary['timing']['elapsed_ms'], 5000)
        self.assertEqual(summary['timing']['stage'], 'preparing')
        self.assertIn(summary['timing']['eta_state'], ('calculating', 'unavailable'))
        self.assertEqual(Job.objects.get(pk=job.pk).elapsed_ms, 5000)

    def test_partial_refinement_does_not_change_eta_rate_or_claim_full_estimate(self):
        job = self.add('stem_fission_large')
        attempt = rq.claim(self.worker, *rq.reserve(self.worker, 1)).attempt
        Job.objects.filter(pk=job.pk).update(total=4, committed=1)
        self.clock.advance(4)
        timing.progress(attempt, 1, 4)
        before = Job.objects.get(pk=job.pk).timing['samples'][-1]
        self.clock.advance(1)
        timing.partial(attempt, 1, 0.9)
        after = Job.objects.get(pk=job.pk).timing['samples'][-1]
        self.assertEqual(after, before)

        # A known current-stage rate is reported as stage-only while future
        # encoding/publication costs have not yet been measured.
        current = Job.objects.get(pk=job.pk)
        estimate = timing.estimate(current)
        self.assertEqual(estimate['eta_state'], 'calculating')
        self.assertIsNone(estimate['eta_seconds'])

    def test_unmeasured_future_publication_never_looks_like_zero_total_eta(self):
        attempt = uuid.uuid4()
        job = self.add()
        job.attempt, job.status, job.total, job.committed = attempt, Job.RUNNING, 2, 2
        job.timing = dict(attempt=str(attempt), anchor=0, base_ms=0, stage='encoding',
                          inference_done=True, stage_progress={'done': 4, 'total': 4},
                          samples=[{'ms': 0, 'p': 0, 'stage': 'encoding'},
                                   {'ms': 10000, 'p': 1, 'stage': 'encoding'}])
        job.elapsed_ms = 10000
        estimate = timing.estimate(job)
        self.assertEqual(estimate['eta_state'], 'stage_estimated')
        self.assertEqual(estimate['eta_scope'], 'stage')
        self.assertEqual(estimate['eta_seconds'], 0.0)

    def test_interrupted_publishing_phase_is_not_an_completed_duration_sample(self):
        attempt = uuid.uuid4()
        job = self.add()
        job.attempt, job.status = attempt, Job.RUNNING
        job.elapsed_ms = 5000
        job.timing = dict(attempt=str(attempt), anchor=4.0, base_ms=4000,
                          elapsed_ms=5000, stage='publishing',
                          stage_entered_ms=4000, stage_ms={}, stage_count={})
        timing.finish_locked(job, stage_name='paused', persisted_only=True)
        job.save(update_fields=['elapsed_ms', 'timing'])
        job.refresh_from_db()
        self.assertNotIn('publishing', job.timing['stage_ms'])
        self.assertNotIn('publishing', job.timing['stage_count'])

    def test_loading_estimate_is_explicitly_limited_to_current_stage(self):
        attempt = uuid.uuid4()
        job = self.add()
        job.attempt, job.status = attempt, Job.RUNNING
        job.timing = dict(attempt=str(attempt), anchor=0, base_ms=0, stage='loading',
                          stage_entered_ms=0, stage_count={'loading': 1},
                          stage_ms={'loading': 6000})
        job.elapsed_ms = 3000
        estimate = timing.estimate(job)
        self.assertEqual(estimate['eta_state'], 'stage_estimated')
        self.assertEqual(estimate['eta_scope'], 'stage')
        self.assertEqual(estimate['eta_seconds'], 3.0)
