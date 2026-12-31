import uuid
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from tempfile import TemporaryDirectory
from unittest.mock import patch

from . import render_queue as rq
from .models import DynamicMix, RenderQueue, RenderJob as Job, SourceFile, SourceTrack


class ReorderTests(TestCase):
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

    def revision(self):
        return RenderQueue.objects.get().revision

    def test_reorder_saves_order_and_new_jobs_append(self):
        a, b, c = self.add(), self.add(), self.add()
        self.assertEqual(list(Job.objects.values_list('id', flat=True)), [a.id, b.id, c.id])
        rq.reorder([c.id, a.id, b.id], self.revision())
        self.assertEqual(list(Job.objects.values_list('id', flat=True)), [c.id, a.id, b.id])
        self.assertEqual(Job.objects.get(id=c.id).sequence, c.sequence)
        d = self.add()
        self.assertGreater(d.rank, max(Job.objects.exclude(pk=d.pk).values_list('rank', flat=True)))
        self.assertEqual(Job.objects.last().id, d.id)

    def test_reserve_and_claim_use_same_rank_order(self):
        a, b, c = self.add(), self.add(), self.add()
        rq.reorder([c.id, a.id, b.id], self.revision())
        args = rq.reserve(self.worker, 1)
        self.assertEqual(args[0], str(c.id))
        claimed = rq.claim(self.worker, *args)
        self.assertEqual(claimed.id, c.id)
        rq.control(c.id, 'cancel')
        rq.finish_attempt(claimed.attempt)
        self.assertEqual(rq.reserve(self.worker, 1)[0], str(a.id))

    def test_paused_job_keeps_priority_but_waits_for_resume(self):
        a, b = self.add(), self.add()
        rq.control(b.id, 'pause')
        rq.reorder([b.id, a.id], self.revision())
        b.refresh_from_db()
        self.assertEqual((b.status, b.reason), (Job.PAUSED, 'manual'))
        args = rq.reserve(self.worker, 1)
        self.assertEqual(args[0], str(a.id))
        active = rq.claim(self.worker, *args)
        self.assertEqual(active.id, a.id)
        rq.control(a.id, 'cancel')
        rq.finish_attempt(active.attempt)
        self.assertIsNone(rq.reserve(self.worker, 1))
        rq.control(b.id, 'resume')
        self.assertEqual(rq.reserve(self.worker, 1)[0], str(b.id))

    def test_reorder_invalidates_dispatch_and_rejects_stale_revision(self):
        a, b = self.add(), self.add()
        stale = rq.reserve(self.worker, 1)
        self.assertEqual(stale[0], str(a.id))
        revision = self.revision()
        rq.reorder([b.id, a.id], revision)
        self.assertIsNone(rq.claim(self.worker, *stale))
        fresh = rq.reserve(self.worker, 1)
        self.assertEqual(fresh[0], str(b.id))
        with self.assertRaises(rq.Conflict):
            rq.reorder([a.id, b.id], revision)
        self.assertEqual(rq.claim(self.worker, *fresh).id, b.id)

    def test_reorder_validates_eligible_job_set_and_http_conflict_snapshot(self):
        a, b = self.add(), self.add()
        active = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        self.assertEqual(active.id, a.id)
        for jobs in ([a.id, b.id], [b.id, b.id], ['not-a-uuid'], []):
            with self.assertRaises(rq.Conflict):
                rq.reorder(jobs, self.revision())
        url = '/api/render-queue/reorder/'
        old_revision = self.revision()
        response = self.client.post(url, {'revision': old_revision, 'jobs': [active.id]}, content_type='application/json')
        self.assertEqual(response.status_code, 409)
        self.assertIn('error', response.json())
        self.assertEqual(response.json()['revision'], old_revision)
        self.assertEqual(response.json()['jobs'][0]['id'], str(active.id))
        # Running/paused rows are outside reorder controls; only b is reorderable here.
        ok = self.client.post(url, {'revision': old_revision, 'jobs': [str(b.id)]}, content_type='application/json')
        self.assertEqual(ok.status_code, 200)
        stale = self.client.post(url, {'revision': old_revision, 'jobs': [str(b.id)]}, content_type='application/json')
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()['revision'], old_revision + 1)
        self.assertIn('jobs', stale.json())

    def test_reorder_rejects_cancelled_and_running_jobs(self):
        a, b = self.add(), self.add()
        rq.control(b.id, 'cancel')
        with self.assertRaises(rq.Conflict):
            rq.reorder([b.id, a.id], self.revision())
        self.assertEqual(Job.objects.get(id=b.id).status, Job.CANCELLED)
        args = rq.reserve(self.worker, 1)
        self.assertEqual(args[0], str(a.id))
        self.assertEqual(rq.claim(self.worker, *args).id, a.id)


class ReorderMigrationTests(TransactionTestCase):
    def test_backfills_rank_from_sequence_on_populated_data(self):
        old = [('api', '0017_stem_fission')]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(old)
        try:
            apps = executor.loader.project_state(old).apps
            apps.get_model('api', 'RenderQueue').objects.create()
            source = apps.get_model('api', 'SourceFile').objects.create()
            track = apps.get_model('api', 'SourceTrack').objects.create(source_file=source)
            mix = apps.get_model('api', 'DynamicMix').objects.create(source_track=track, separator='deformer')
            job = apps.get_model('api', 'RenderJob').objects.create(source=track, dynamic=mix, specification={})
            jobs = apps.get_model('api', 'RenderJob').objects
            first_sequence = job.sequence
        finally:
            MigrationExecutor(connection).migrate(latest)
        from .models import RenderJob, RenderQueue
        migrated = RenderJob.objects.get(pk=first_sequence)
        self.assertEqual(migrated.rank, migrated.sequence)
        self.assertEqual(migrated.rank, first_sequence)
        self.assertEqual(RenderQueue.objects.get().revision, 0)
        self.assertEqual(list(RenderJob.objects.values_list('pk', flat=True)), [first_sequence])
