import uuid
from unittest.mock import patch
from tempfile import TemporaryDirectory
from django.test import TestCase

from . import render_queue as rq
from .models import DynamicMix, SourceTrack, SourceFile, RenderJob as Job, RenderQueue, TaskStatus


class QueueTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict('os.environ', RENDER_CHECKPOINT_DIR=directory.name)
        env.start()
        self.addCleanup(env.stop)
        self.worker = uuid.uuid4()
        rq.recover(self.worker, rq.worker_profile())

    def add(self, separator='deformer'):
        track = SourceTrack.objects.create(source_file=SourceFile.objects.create())
        mix = DynamicMix.objects.create(source_track=track, separator=separator)
        return rq.enqueue(mix, RenderQueue.objects.get(), 'test')

    def resume(self):
        rq.global_action('resume', str(RenderQueue.objects.get().generation))

    def test_recovery(self):
        a, b, c = self.add(), self.add(), self.add()
        rq.control(b.id, 'pause')
        args = rq.reserve(self.worker, 1)
        claimed = rq.claim(self.worker, *args)
        self.assertEqual(claimed.id, a.id)
        self.assertIsNone(rq.claim(self.worker, *args))
        self.assertIsNone(rq.reserve(self.worker, 1))
        old = RenderQueue.objects.get()
        self.worker = uuid.uuid4()
        rq.recover(self.worker, {})
        self.assertEqual(list(Job.objects.values_list('reason', flat=True)), ['interrupted', 'manual', ''])
        self.assertEqual(Job.objects.get(id=c.id).status, Job.QUEUED)
        self.assertIsNone(rq.reserve(self.worker, 1))
        self.assertIsNone(rq.claim(old.worker, *args))
        with self.assertRaises(rq.Conflict):
            rq.global_action('resume', str(old.generation))
        self.resume()
        self.assertIsNone(rq.claim(self.worker, *args))
        self.assertEqual(rq.reserve(self.worker, 1)[0], str(a.id))
        self.assertEqual(Job.objects.get(id=b.id).status, Job.PAUSED)

    def test_controls(self):
        a, b = self.add(), self.add()
        active = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        for _ in range(2):
            rq.control(a.id, 'pause')
        self.assertEqual(Job.objects.get(id=a.id).status, Job.PAUSING)
        rq.finish_attempt(active.attempt)
        self.assertEqual(rq.reserve(self.worker, 1)[0], str(b.id))
        rq.global_action('pause', None)
        for _ in range(2):
            rq.control(a.id, 'resume')
        self.assertIsNone(rq.reserve(self.worker, 1))
        self.resume()
        self.assertEqual(rq.reserve(self.worker, 1)[0], str(a.id))
        for _ in range(2):
            rq.control(a.id, 'cancel')
        self.assertFalse(DynamicMix.objects.filter(pk=a.dynamic_id).exists())
        self.assertEqual(Job.objects.get(id=a.id).status, Job.CANCELLED)
        self.assertEqual(rq.reserve(self.worker, 1)[0], str(b.id))

    def test_queued_only_waits_through_recovery_and_redelivery(self):
        job = self.add()
        stale = rq.reserve(self.worker, 1)
        rq.recover(self.worker, rq.worker_profile(), validating=True)
        with self.assertRaises(rq.Conflict):
            self.resume()
        rq.recover(self.worker, rq.worker_profile())
        for _ in range(2):
            state = self.client.get('/api/render-queue/').json()
            self.assertTrue(state['recovered'] and state['paused'])
            self.assertEqual(state['jobs'][0]['status'], Job.QUEUED)
            self.assertIsNone(rq.claim(self.worker, *stale))
            self.assertIsNone(rq.reserve(self.worker, 1))
        self.resume()
        fresh = rq.reserve(self.worker, 1)
        self.assertIsNone(rq.claim(self.worker, *stale))
        self.assertEqual(rq.claim(self.worker, *fresh).id, job.id)

    def test_reorder_preserves_manual_pause_and_recovery(self):
        a, b, c = self.add(), self.add(), self.add()
        rq.control(b.id, 'pause')
        old = rq.reserve(self.worker, 1)
        before = self.client.get('/api/render-queue/').json()
        response = self.client.post('/api/render-queue/reorder/', {
            'order_revision': before['order_revision'], 'ids': [b.id, c.id, a.id],
        }, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(rq.claim(self.worker, *old))
        self.assertEqual(rq.reserve(self.worker, 1)[0], str(c.id))
        self.worker = uuid.uuid4()
        rq.recover(self.worker, rq.worker_profile())
        snapshot = self.client.get('/api/render-queue/').json()
        self.assertEqual([row['id'] for row in snapshot['jobs']], list(map(str, (b.id, c.id, a.id))))
        self.assertIsNone(rq.reserve(self.worker, 1))
        self.resume()
        self.assertEqual(rq.reserve(self.worker, 1)[0], str(c.id))
        self.assertEqual(Job.objects.get(id=b.id).reason, 'manual')

    def test_reorder_rejects_stale_membership_and_double_submission(self):
        a, b, c = self.add(), self.add(), self.add()
        revision = self.client.get('/api/render-queue/').json()['order_revision']
        active = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        with self.assertRaises(rq.Conflict):
            rq.reorder(list(map(str, (c.id, b.id, a.id))), revision)
        revision = self.client.get('/api/render-queue/').json()['order_revision']
        rq.reorder(list(map(str, (c.id, b.id))), revision)
        with self.assertRaises(rq.Conflict):
            rq.reorder(list(map(str, (b.id, c.id))), revision)
        revision = self.client.get('/api/render-queue/').json()['order_revision']
        rq.control(b.id, 'cancel')
        with self.assertRaises(rq.Conflict):
            rq.reorder(list(map(str, (b.id, c.id))), revision)
        a.refresh_from_db()
        self.assertEqual((a.status, a.attempt), (Job.RUNNING, active.attempt))

    def test_device_guard(self):
        from . import tasks, render_worker
        self.assertFalse(rq.uses_accelerator({'env': {'SEPARATION_DEVICE': 'cpu'}}))
        rq.recover(self.worker, {'env': {'SEPARATION_DEVICE': 'auto'}})
        self.add()
        args = rq.reserve(self.worker, 1)
        with patch.object(render_worker, 'session', self.worker), patch.object(tasks, 'create_mix') as run:
            with render_worker.lock('device'):
                tasks.render(*args)
            run.assert_not_called()
            tasks.render(*args)
            tasks.render(*args)
            run.assert_called_once()

    def test_empty_and_unsupported(self):
        self.assertFalse(RenderQueue.objects.get().paused)
        rq.global_action('pause', None)
        rq.recover(self.worker, {})
        self.assertTrue(RenderQueue.objects.get().paused)
        self.resume()
        job = self.add('spleeter')
        active = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        rq.global_action('pause', None)
        rq.finish_attempt(active.attempt)
        self.resume()
        self.assertIsNone(rq.reserve(self.worker, 1))
        with self.assertRaises(rq.Conflict):
            rq.control(job.id, 'resume')
        rq.control(job.id, 'restart', 'test')
        self.assertEqual(rq.reserve(self.worker, 1)[0], str(job.id))

    def test_failed(self):
        job = self.add()
        active = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        rq.finish_attempt(active.attempt, RuntimeError('error'))
        rq.recover(self.worker, {})
        job.refresh_from_db()
        self.assertEqual(job.status, Job.FAILED)
        self.assertEqual(job.target.status, TaskStatus.ERROR)

    def test_http_and_stale_tasks(self):
        from . import tasks, render_worker
        job = self.add()
        base = '/api/render-queue/'
        url = f'/api/render-jobs/{job.id}/'
        self.client.post(base + 'pause/')
        data = self.client.get(base).json()
        self.assertTrue(data['paused'])
        self.assertEqual(data['jobs'][0]['sequence'], job.sequence)
        with patch.object(render_worker, 'session', self.worker), patch.object(tasks, 'create_mix') as run:
            tasks.create_dynamic_mix(str(job.dynamic_id))
            tasks.create_static_mix(str(job.dynamic_id))
            run.assert_not_called()
        self.client.post(url + 'pause/')
        self.client.post(base + 'resume/', {'generation': data['generation']})
        self.assertIsNone(rq.reserve(self.worker, 1))
        self.assertEqual(self.client.post(url + 'resume/').status_code, 200)
        self.assertEqual(self.client.post(url + 'cancel/').json()['history'][0]['status'], Job.CANCELLED)

    def test_abandoned_attempt_gates_other_jobs(self):
        from . import render_worker
        self.add()
        active = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        waiting = self.add()
        with patch.object(render_worker, 'session', self.worker):
            render_worker.reconcile(1)
        active.refresh_from_db()
        waiting.refresh_from_db()
        self.assertEqual((active.status, active.reason), (Job.PAUSED, 'interrupted'))
        self.assertIsNone(waiting.dispatch)
        self.assertTrue(RenderQueue.objects.get().recovered)

    def test_stale_reservation_cannot_exceed_capacity(self):
        first, second = self.add(), self.add()
        rq.control(first.id, 'pause')
        old = rq.reserve(self.worker, 1)
        rq.control(first.id, 'resume')
        a = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        self.assertEqual(first.id, a.id)
        self.assertIsNone(rq.claim(self.worker, *old))
        rq.control(first.id, 'cancel')
        rq.finish_attempt(a.attempt)
        second.refresh_from_db()
        self.assertEqual(second.status, Job.QUEUED)

    def test_frozen_profile_and_early_resume(self):
        job = self.add()
        snapshot = job.specification
        rq.recover(self.worker, {'env': {'DEFORMER_BATCH_SIZE': '99'}})
        rq.control(job.id, 'resume')
        self.assertIsNone(rq.reserve(self.worker, 1))
        self.resume()
        claimed = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        self.assertEqual(claimed.specification, snapshot)
        rq.global_action('pause', None)
        with self.assertRaises(rq.Conflict):
            self.resume()
        rq.finish_attempt(claimed.attempt)
        self.resume()
        self.assertEqual(rq.reserve(self.worker, 1)[0], str(job.id))
