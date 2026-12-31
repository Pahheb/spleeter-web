import numpy as np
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

    def test_base_adapter_identity_is_accepted_but_changed_weights_are_not(self):
        from pathlib import Path
        from . import native_cache
        adapter = Path(__file__).parent / 'separators' / 'deformer_separator.py'
        base_hash = 'db7255a138469bd44a3579324e59f10908b47ed48f8771ca9733e3adbd1c83ea'
        self.assertEqual(native_cache.canonical_file_digest(adapter), base_hash)
        self.job.refresh_from_db()
        execution = self.job.execution
        execution['identity']['files'] = [base_hash]
        self.job.execution = execution
        self.job.save(update_fields=['execution'])
        session = cp.Checkpoint(self.job.attempt)
        session.identity['files'] = [native_cache.canonical_file_digest(adapter)]
        self.assertEqual(session.begin(self.result * 0, self.weights * 0, **self.plan), 1)

        self.job.refresh_from_db()
        execution = self.job.execution
        execution['identity']['files'] = [base_hash, 'old-weight-digest']
        self.job.execution = execution
        self.job.save(update_fields=['execution'])
        session = cp.Checkpoint(self.job.attempt)
        session.identity['files'] = [native_cache.canonical_file_digest(adapter), 'new-weight-digest']
        with self.assertRaises(rq.Incompatible):
            session.begin(self.result * 0, self.weights * 0, **self.plan)

    def test_cc05_adapter_identity_is_accepted_but_other_weights_are_not(self):
        from pathlib import Path
        from . import native_cache
        adapter = Path(__file__).parent / 'separators' / 'deformer_separator.py'
        cc05_hash = 'b13a346e789f4a6e9419b4989c2ad9f47b5664c2f80c533a1b17e21fc2eb3c0a'
        eda_hash = 'db7255a138469bd44a3579324e59f10908b47ed48f8771ca9733e3adbd1c83ea'
        self.assertEqual(native_cache.canonical_file_digest(adapter), eda_hash)
        execution = self.job.execution
        execution['identity']['files'] = [cc05_hash]
        self.job.execution = execution
        self.job.save(update_fields=['execution'])
        session = cp.Checkpoint(self.job.attempt)
        session.identity['files'] = [eda_hash]
        self.assertEqual(session.begin(self.result * 0, self.weights * 0, **self.plan), 1)

        execution['identity']['files'] = [cc05_hash, 'old-weight-digest']
        self.job.execution = execution
        self.job.save(update_fields=['execution'])
        session = cp.Checkpoint(self.job.attempt)
        session.identity['files'] = [eda_hash, 'new-weight-digest']
        with self.assertRaises(rq.Incompatible):
            session.begin(self.result * 0, self.weights * 0, **self.plan)

    def test_only_latest_batch_missing(self):
        self.store.commit(self.result + 100, self.weights + 100, 2)
        (self.store.folder / self.job.batches.last().prefix).unlink()
        rq.recover(self.worker, {})
        cp.recover_files()
        self.job.refresh_from_db()
        self.assertEqual(self.job.committed, 1)
        self.assertFalse(self.job.restart_required)
        self.assertTrue(RenderQueue.objects.get().paused)
        rq.global_action('resume', str(RenderQueue.objects.get().generation))
        job = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        self.store = cp.Checkpoint(job.attempt)
        self.assertEqual(self.restore(), 1)
        self.assertTrue(self.norm[:8].equal(self.weights[:8]))
        self.store.commit(self.result, self.weights, 2)
        self.assertEqual(self.job.batches.count(), 2)

    def test_incompatible_format_and_identity(self):
        self.store.identity['files'] = ['different_weights']
        with self.assertRaises(rq.Incompatible):
            self.restore()
        self.store.job.execution = {}
        with self.assertRaises(rq.Incompatible):
            self.restore()
        self.store = cp.Checkpoint(self.job.attempt)
        self.restore()
        self.store.commit(self.result, self.weights, 2)
        self.job.refresh_from_db()
        self.job.execution['version'] += 1
        self.job.save()
        rq.recover(self.worker, {})
        cp.recover_files()
        self.job.refresh_from_db()
        self.assertTrue(self.job.restart_required)
        self.assertEqual(self.job.committed, 2)

    def test_cancel_removes_checkpoint_after_commit(self):
        self.assertTrue(self.store.folder.is_dir())
        rq.control(self.job.id, 'cancel')
        self.assertFalse(self.store.folder.exists())
        self.assertFalse(self.job.batches.exists())
        with self.assertRaises(rq.Interrupted):
            self.store.boundary()

    def exercise(self, render, reference):
        job = self.job
        job.refresh_from_db()
        job.batches.all().delete()
        type(job).objects.filter(pk=job.pk).update(execution={}, committed=0, total=0)
        commits = []
        for _ in range(2):
            session = cp.Checkpoint(job.attempt)
            write = session.commit

            def pause(acc, norm, count):
                commits.append(count)
                rq.control(job.id, 'pause')
                write(acc, norm, count)

            session.commit = pause
            with self.assertRaises(rq.Interrupted):
                render(session)
            rq.finish_attempt(job.attempt)
            rq.control(job.id, 'resume')
            job = rq.claim(self.worker, *rq.reserve(self.worker, 1))
        actual = render(cp.Checkpoint(job.attempt))
        job.refresh_from_db()
        self.assertEqual(list(job.batches.values_list('next_window', flat=True))[:2], commits)
        self.assertEqual(job.committed, job.total)
        self.assertEqual(list(actual), list(reference))
        for name in actual:
            np.testing.assert_array_equal(actual[name], reference[name])

    def test_bs_real_loop(self):
        from types import SimpleNamespace
        from .separators.bs_roformer_separator import BSRoformerSeparator
        adapter = BSRoformerSeparator(cpu_separation=True)
        adapter.config = SimpleNamespace(
            model=SimpleNamespace(stereo=True, stft_hop_length=4),
            inference=SimpleNamespace(dim_t=9, num_overlap=3, batch_size=2),
            training=SimpleNamespace(instruments=['vocals', 'other']))
        wave = np.random.default_rng(42).standard_normal((2, 101)).astype('float32')

        def render(session):
            adapter.session = session
            return adapter.demix(wave, lambda x, stem_indices: x[:, None] ** 2, ['other'])

        self.exercise(render, render(None))
        for fraction in (0., .125, .375, .5, .875):
            adapter.overlap_fraction = fraction
            self.exercise(render, render(None))

    @skipUnless(os.getenv('DEFORMER_AUDIO_TESTS') == '1', 'requires DeFormer')
    def test_deformer_real_loop(self):
        import torch
        from deformer import Separator
        from deformer.model import DeFormer, DeFormerConfig
        from .separators.deformer_separator import DeformerSeparator
        torch.manual_seed(8)
        cfg = DeFormerConfig(segment_samples=44100, dims=[4, 16, 32], slot_width=32, n_demix_layers=1)
        engine = Separator(DeFormer(cfg).eval(), overlap=.3, batch_size=1)
        wave = torch.randn(1, 96013)
        adapter = DeformerSeparator(dict(lowmem=False), 'cpu', 0)
        adapter.slice_elements = 20000

        def render(session):
            adapter.session = session
            return adapter.infer(engine, wave, 48000, ('drums', 'piano'))

        self.exercise(render, render(None))
