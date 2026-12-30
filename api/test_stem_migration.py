from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class StemMigrationTests(TransactionTestCase):
    """Populate 0013 only inside the disposable Django test database."""

    def test_existing_rows(self):
        old = [('api', '0013_alter_staticmix_unique_together_and_more')]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(old)
        try:
            apps = executor.loader.project_state(old).apps
            source = apps.get_model('api', 'SourceFile').objects.create(file='uploads/example/source.wav')
            track = apps.get_model('api', 'SourceTrack').objects.create(source_file=source, artist='A', title='B')
            fields = dict(source_track=track, separator='htdemucs', separator_args={'random_shifts': 2}, bitrate=0)
            static = apps.get_model('api', 'StaticMix').objects.create(
                **fields, drums=False, vocals=True, bass=False, other=False, file='separate/example/static.wav')
            dynamic = apps.get_model('api', 'DynamicMix').objects.create(
                **fields, vocals_file='separate/example/vocals.wav')
        finally:
            MigrationExecutor(connection).migrate(latest)

        from .models import StaticMix, DynamicMix
        restored = StaticMix.objects.get(pk=static.pk)
        self.assertIsNone(restored.selected_parts)
        self.assertEqual(restored.parts(), ['vocals'])
        self.assertEqual(restored.file.name, static.file.name)
        self.assertEqual(restored.separator_args, {'random_shifts': 2})
        restored = DynamicMix.objects.get(pk=dynamic.pk)
        self.assertEqual(restored.stem_files()['vocals'].name, dynamic.vocals_file.name)
        self.assertEqual(restored.source_track.source_file.file.name, source.file.name)

    def test_interrupted_and_queued_before_checkpoint_support(self):
        old = [('api', '0015_mix_inference_precision')]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(old)
        try:
            apps = executor.loader.project_state(old).apps
            source = apps.get_model('api', 'SourceFile').objects.create(file='uploads/legacy/example.wav')
            track = apps.get_model('api', 'SourceTrack').objects.create(source_file=source)
            fields = dict(source_track=track, separator='deformer', bitrate=0,
                          separator_args={'mode': 12, 'checkpoint': 's', 'overlap': .35})
            running = apps.get_model('api', 'StaticMix').objects.create(
                **fields, drums=False, vocals=True, bass=False, other=False,
                selected_parts='vocals,wind', status=1, inference_precision='fp16')
            queued = apps.get_model('api', 'DynamicMix').objects.create(**fields, status=0)
            done = apps.get_model('api', 'DynamicMix').objects.create(
                **fields, status=2, inference_precision='fp32', vocals_file='separate/legacy/vocals.wav')
        finally:
            MigrationExecutor(connection).migrate(latest)
        from .models import RenderQueue, RenderJob, DynamicMix
        self.assertTrue(RenderQueue.objects.get().paused)
        a, b = RenderJob.objects.all()
        self.assertEqual((a.static_id, a.status, a.reason), (running.pk, 'Paused', 'legacy'))
        self.assertTrue(a.restart_required)
        self.assertEqual(a.specification['parts'], ['vocals', 'wind'])
        self.assertEqual(a.specification['precision'], 'fp16')
        self.assertEqual(a.committed, 0)
        self.assertEqual((b.dynamic_id, b.status), (queued.pk, 'Queued'))
        self.assertEqual(b.specification['args'], queued.separator_args)
        self.assertEqual(DynamicMix.objects.get(pk=done.pk).vocals_file.name, done.vocals_file.name)
