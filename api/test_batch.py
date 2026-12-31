import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import uuid
import wave
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from . import render_queue as rq
from .models import BatchSubmission, RenderJob, SourceFile, SourceTrack


def audio(amplitude=0):
    data = io.BytesIO()
    with wave.open(data, 'wb') as stream:
        stream.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        stream.writeframes(amplitude.to_bytes(2, 'little') * 400)
    return data.getvalue()


class BatchTests(TestCase):
    def setUp(self):
        media = TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.media = Path(media.name)
        settings = self.settings(MEDIA_ROOT=media.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.worker = uuid.uuid4()
        rq.recover(self.worker, {'capacity': 1})
        rq.global_action('pause', None)

    def upload(self, key, *, filename='song.wav', content=None, kind='dynamic', options=None):
        config = {'separator': 'spleeter', 'separator_args': {}, 'bitrate': 256}
        config.update(options or {})
        return self.client.post('/api/render-batch/item/', {
            'key': str(key), 'kind': kind, 'options': json.dumps(config),
            'file': SimpleUploadedFile(filename, audio() if content is None else content),
        })

    def test_receipt_binds_content_filename_type_and_options(self):
        key = uuid.uuid4()
        result = self.upload(key)
        self.assertEqual(result.status_code, 201, result.content)
        self.assertEqual(self.upload(key).json(), result.json())
        for change in (
            {'filename': 'other.wav'},
            {'content': audio(1)},
            {'kind': 'static'},
            {'options': {'bitrate': 0}},
        ):
            self.assertEqual(self.upload(key, **change).status_code, 409)
        self.assertEqual(SourceTrack.objects.count(), 1)
        self.assertEqual(RenderJob.objects.count(), 1)
        self.assertIsNone(rq.reserve(self.worker, 1))

    def test_failed_rows_can_be_corrected_without_repeating_successes(self):
        valid, invalid = uuid.uuid4(), uuid.uuid4()
        first = self.upload(valid)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(self.upload(invalid, options={'separator': 'bad'}).status_code, 400)
        self.assertEqual(self.upload(invalid, filename='malformed.wav', content=b'invalid').status_code, 400)
        self.assertEqual(len([path for path in self.media.rglob('*') if path.is_file()]), 1)
        self.assertEqual(SourceFile.objects.count(), 1)
        self.assertEqual(BatchSubmission.objects.count(), 1)
        correction = self.upload(invalid, filename='corrected.wav', kind='static', options={'parts': ['vocals']})
        self.assertEqual(correction.status_code, 201, correction.content)
        self.assertEqual(self.upload(valid).json(), first.json())
        self.assertEqual(list(RenderJob.objects.values_list('id', flat=True)), [
            uuid.UUID(first.json()['job']), uuid.UUID(correction.json()['job']),
        ])

    def test_unexpected_storage_return_never_deletes_existing_media(self):
        source = SourceFile.objects.create(file=SimpleUploadedFile('existing.wav', audio()))
        old_name = source.file.name
        storage = source.file.storage
        with patch.object(storage, 'save', return_value=old_name), patch.object(storage, 'delete') as delete:
            self.assertEqual(self.upload(uuid.uuid4()).status_code, 503)
        delete.assert_not_called()
        self.assertTrue(storage.exists(old_name))
        self.assertEqual(SourceFile.objects.count(), 1)
