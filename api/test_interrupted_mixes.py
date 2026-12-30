from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from api.models import DynamicMix, SourceFile, SourceTrack, StaticMix, TaskStatus


class InterruptedMixTests(TestCase):
    def test_recovery_is_explicit_idempotent_and_preserves_files(self):
        track = SourceTrack.objects.create(source_file=SourceFile.objects.create(file='uploads/source.wav'))
        mixes = [
            model.objects.create(source_track=track, status=status, bitrate=int(status), separator='deformer',
                                 **(dict(vocals=True, drums=False, bass=False, other=False)
                                    if model is StaticMix else {}))
            for model, status in (
                (StaticMix, TaskStatus.IN_PROGRESS),
                (DynamicMix, TaskStatus.IN_PROGRESS),
                (StaticMix, TaskStatus.QUEUED),
                (DynamicMix, TaskStatus.DONE),
            )
        ]
        done = mixes[-1]
        done.vocals_file = 'separate/previous.wav'
        done.save(update_fields=['vocals_file'])
        call_command('recover_interrupted_mixes', stdout=StringIO())
        self.assertEqual(StaticMix.objects.filter(status=TaskStatus.IN_PROGRESS).count(), 1)
        call_command('recover_interrupted_mixes', workers_stopped=True, stdout=StringIO())
        output = StringIO()
        call_command('recover_interrupted_mixes', workers_stopped=True, stdout=output)
        self.assertEqual(output.getvalue().count('0 marked failed'), 2)
        for mix in mixes:
            mix.refresh_from_db()
        self.assertEqual([mix.status for mix in mixes], [
            TaskStatus.ERROR, TaskStatus.ERROR, TaskStatus.QUEUED, TaskStatus.DONE,
        ])
        self.assertIn('interrupted', mixes[0].error)
        self.assertIsNotNone(mixes[1].date_finished)
        self.assertEqual(done.vocals_file.name, 'separate/previous.wav')
        self.assertEqual(track.source_file.file.name, 'uploads/source.wav')
