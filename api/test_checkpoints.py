import os
from tempfile import TemporaryDirectory
import uuid
from unittest.mock import patch
from unittest import skipUnless
from django.test import TransactionTestCase

from . import checkpoints as cp, render_queue as rq
from .models import RenderQueue, SourceFile, SourceTrack, DynamicMix


@skipUnless(os.getenv('SEPARATION_AUDIO_TESTS') == '1', 'requires torch')
class CheckpointTests(TransactionTestCase):
    def setUp(self):
        import torch
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, RENDER_CHECKPOINT_DIR=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.worker = uuid.uuid4()
        rq.recover(self.worker, {})
        track = SourceTrack.objects.create(source_file=SourceFile.objects.create())
        mix = DynamicMix.objects.create(source_track=track, separator='deformer')
        rq.enqueue(mix, RenderQueue.objects.get(), 'test')
        self.job = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        self.result = torch.arange(80, dtype=torch.float32).reshape(2, 2, 20)
        self.weights = torch.arange(20, dtype=torch.float32)
        self.plan = dict(starts=[0, 4, 8, 12], batch=1, length=8, names=['a', 'b'])
        self.store = cp.Checkpoint(self.job.attempt)
        self.restore()
        self.store.commit(self.result, self.weights, 1)

    def restore(self):
        self.acc, self.norm = self.result * 0, self.weights * 0
        return self.store.begin(self.acc, self.norm, **self.plan)

    def test_interrupted_publication(self):
        for point in ['write', 'file-sync', 'rename', 'directory-sync', 'manifest', 'committed']:
            def fail(stage):
                if stage == point:
                    raise OSError('injected')
            with patch.object(cp, 'fault', fail), self.assertRaises(OSError):
                self.store.commit(self.result + 100, self.weights + 100, 2)
            self.store = cp.Checkpoint(self.job.attempt)
            committed = 2 if point == 'committed' else 1
            self.assertEqual(self.restore(), committed)
            self.assertTrue(self.acc[..., :4].equal(self.result[..., :4]))
            offset = 100 if committed == 2 else 0
            self.assertTrue(self.norm[4:8].equal(self.weights[4:8] + offset))
            self.assertFalse(self.acc[..., 4 + committed * 4:].any())

    def test_multiple_cycles(self):
        for count in (2, 3, 4):
            self.store.commit(self.result, self.weights, count)
            self.store = cp.Checkpoint(self.job.attempt)
            self.assertEqual(self.restore(), count)
        self.assertTrue(self.acc.equal(self.result))
        self.assertTrue(self.norm.equal(self.weights))
        self.assertEqual(len(list(self.store.folder.glob('*.f32'))), 5)

    def test_incompatible_and_corrupt(self):
        self.plan.update(length=9)
        with self.assertRaises(rq.Incompatible):
            self.restore()
        self.plan.update(length=8)
        (self.store.folder / self.job.batches.get().tail).write_bytes(b'invalid')
        with self.assertRaises(rq.Incompatible):
            self.restore()
        cp.recover_files()
        self.job.refresh_from_db()
        self.assertTrue(self.job.restart_required)

    def test_no_space(self):
        with patch.object(cp.shutil, 'disk_usage') as usage:
            usage.return_value.free = 0
            with self.assertRaises(OSError):
                self.store.commit(self.result, self.weights, 2)
        self.assertEqual(self.restore(), 1)
