import io
import json
import os
import tempfile
import uuid
import wave
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.utils import IntegrityError
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient
from concurrent.futures import ThreadPoolExecutor

from . import render_queue as rq
from . import fission as sf
from .models import (BatchSubmission, DynamicMix, RenderJob, RenderQueue,
                     SourceFile, SourceTrack, StaticMix)


def wav_bytes(seconds=0.05):
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b'\x00\x00' * int(8000 * seconds))
    return buffer.getvalue()


@override_settings(DEFORMER_ENABLED=True, STEM_FISSION_ENABLED=True)
class BatchSubmissionTests(TransactionTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        overrides = override_settings(MEDIA_ROOT=directory.name,
                                      DEFAULT_FILE_STORAGE='api.storage.FileSystemStorage')
        overrides.enable()
        self.addCleanup(overrides.disable)
        env = patch.dict(os.environ, RENDER_CHECKPOINT_DIR=str(self.root / 'jobs'))
        env.start()
        self.addCleanup(env.stop)
        self.worker = uuid.uuid4()
        self.profile = dict(env={'SEPARATION_DEVICE': 'cpu'}, cache=False, fission=['bf16', 'fp32'])
        rq.recover(self.worker, self.profile)
        self.client = APIClient()

    def post(self, key=None, filename='song.wav', kind='dynamic', config=None, data=None,
             content_type='audio/wav', client=None):
        payload = {
            'idempotency_key': key or str(uuid.uuid4()),
            'kind': kind,
            'config': json.dumps(config if config is not None else {
                'separator': 'deformer',
                'separator_args': {'checkpoint': 's', 'mode': 4},
                'bitrate': 0,
            }),
            'file': SimpleUploadedFile(filename, data if data is not None else wav_bytes(),
                                       content_type=content_type),
        }
        return (client or self.client).post('/api/batch/items/', payload, format='multipart')

    def upload_files(self):
        root = self.root / 'uploads'
        return sorted(path for path in root.rglob('*') if path.is_file()) if root.exists() else []

    def test_creates_source_mix_and_job_and_replays_idempotently(self):
        key = str(uuid.uuid4())
        revision = RenderQueue.objects.get().revision
        response = self.post(key=key, filename='First Song.wav', kind='dynamic')
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertFalse(body['replayed'])
        self.assertEqual(body['mix_type'], 'dynamic')
        self.assertEqual(body['title'], 'First Song')
        self.assertEqual(body['artist'], 'Unknown artist')
        self.assertEqual(body['status'], 'Queued')
        self.assertEqual(DynamicMix.objects.count(), 1)
        self.assertEqual(SourceTrack.objects.count(), 1)
        self.assertEqual(SourceFile.objects.count(), 1)
        job = RenderJob.objects.get()
        self.assertEqual(str(job.id), body['render'])
        self.assertEqual(str(job.dynamic_id), body['mix'])
        self.assertEqual(job.source_id, uuid.UUID(body['source_track']))
        self.assertEqual(RenderQueue.objects.get().revision, revision + 1)
        files = self.upload_files()
        self.assertEqual(len(files), 1)

        replay = self.post(key=key, filename='First Song.wav', kind='dynamic')
        self.assertEqual(replay.status_code, 200, replay.content)
        replay_body = replay.json()
        self.assertTrue(replay_body['replayed'])
        self.assertEqual(replay_body['mix'], body['mix'])
        self.assertEqual(replay_body['render'], body['render'])
        self.assertEqual(DynamicMix.objects.count(), 1)
        self.assertEqual(SourceTrack.objects.count(), 1)
        self.assertEqual(SourceFile.objects.count(), 1)
        self.assertEqual(RenderJob.objects.count(), 1)
        self.assertEqual(self.upload_files(), files)

    def test_idempotency_key_conflicts_when_file_kind_or_settings_change(self):
        key = str(uuid.uuid4())
        config = {
            'separator': 'deformer',
            'separator_args': {'checkpoint': 's', 'mode': 4},
            'bitrate': 0,
        }
        first = self.post(key=key, config=config)
        self.assertEqual(first.status_code, 201, first.content)

        reordered_config = dict(reversed(list(config.items())))
        equivalent = self.post(key=key, config=reordered_config)
        self.assertEqual(equivalent.status_code, 200, equivalent.content)
        self.assertTrue(equivalent.json()['replayed'])

        changed_file = self.post(key=key, config=config, data=wav_bytes(seconds=0.06))
        changed_kind = self.post(key=key, config=config, kind='static')
        changed_settings = self.post(key=key, config={**config, 'bitrate': 1})
        for response in (changed_file, changed_kind, changed_settings):
            self.assertEqual(response.status_code, 409, response.content)
            self.assertIn('different request', response.json()['errors'][0])
        self.assertEqual(BatchSubmission.objects.count(), 1)
        self.assertEqual(SourceFile.objects.count(), 1)
        self.assertEqual(RenderJob.objects.count(), 1)
        self.assertEqual(len(self.upload_files()), 1)

    def test_concurrent_identical_submissions_create_one_result(self):
        key = str(uuid.uuid4())
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(
                lambda _: self.post(key=key, client=APIClient()), range(2)))
        self.assertEqual(sorted(response.status_code for response in responses), [200, 201])
        self.assertEqual(BatchSubmission.objects.count(), 1)
        self.assertEqual(SourceFile.objects.count(), 1)
        self.assertEqual(SourceTrack.objects.count(), 1)
        self.assertEqual(DynamicMix.objects.count(), 1)
        self.assertEqual(RenderJob.objects.count(), 1)
        self.assertEqual(len(self.upload_files()), 1)

    def test_source_insert_failure_after_storage_removes_unrecorded_file(self):
        with patch('api.views.SourceFile.save', side_effect=IntegrityError('injected source insert failure')):
            response = self.post(key=str(uuid.uuid4()))
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(SourceFile.objects.count(), 0)
        self.assertEqual(SourceTrack.objects.count(), 0)
        self.assertEqual(self.upload_files(), [])

    def test_failed_storage_write_preserves_existing_same_named_file(self):
        existing = self.root / 'uploads' / 'song.wav'
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b'existing')
        with patch('django.core.files.storage.FileSystemStorage._save',
                   side_effect=OSError('injected storage write failure')):
            response = self.post(key=str(uuid.uuid4()), filename='song.wav')
        self.assertEqual(response.status_code, 500, response.content)
        self.assertTrue(existing.is_file())
        self.assertEqual(existing.read_bytes(), b'existing')
        self.assertEqual(SourceFile.objects.count(), 0)
        self.assertEqual(SourceTrack.objects.count(), 0)

    def test_idempotency_filename_is_effective_request_identity(self):
        key = str(uuid.uuid4())
        first = self.post(key=key, filename='one.wav')
        self.assertEqual(first.status_code, 201, first.content)
        renamed = self.post(key=key, filename='two.wav')
        self.assertEqual(renamed.status_code, 409, renamed.content)
        self.assertIn('different request', renamed.json()['errors'][0])

    def test_shared_static_config_for_multiple_files(self):
        config = {
            'separator': 'deformer',
            'separator_args': {'checkpoint': 's', 'mode': 4, 'overlap': 0.5},
            'bitrate': 1,
            'parts': ['vocals', 'drums'],
            'inference_precision': 'fp32',
        }
        first = self.post(key=str(uuid.uuid4()), filename='b.wav', kind='static', config=config)
        second = self.post(key=str(uuid.uuid4()), filename='a.wav', kind='static', config=config)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(StaticMix.objects.count(), 2)
        self.assertEqual(RenderJob.objects.count(), 2)
        for mix in StaticMix.objects.all():
            self.assertEqual(mix.parts(), ['vocals', 'drums'])
            self.assertEqual(mix.bitrate, 1)
            self.assertEqual(mix.inference_precision, 'fp32')
        jobs = list(RenderJob.objects.order_by('rank', 'sequence'))
        self.assertEqual([job.rank for job in jobs], [1, 2])
        self.assertEqual([job.status for job in jobs], [RenderJob.QUEUED, RenderJob.QUEUED])

    def test_rollback_and_cleanup_on_validation_and_mix_failure(self):
        key = str(uuid.uuid4())
        bad_parts = self.post(key=key, kind='static', config={
            'separator': 'deformer',
            'separator_args': {'checkpoint': 's', 'mode': 4},
            'bitrate': 0,
            'parts': [],
        })
        self.assertEqual(bad_parts.status_code, 400, bad_parts.content)
        self.assertEqual(SourceFile.objects.count(), 0)
        self.assertEqual(SourceTrack.objects.count(), 0)
        self.assertEqual(StaticMix.objects.count(), 0)
        self.assertEqual(RenderJob.objects.count(), 0)
        self.assertEqual(BatchSubmission.objects.count(), 0)
        self.assertEqual(self.upload_files(), [])

        bad_separator = self.post(key=str(uuid.uuid4()), config={
            'separator': 'spleeter_5stems_bogus',
            'separator_args': {},
            'bitrate': 0,
        })
        self.assertEqual(bad_separator.status_code, 400, bad_separator.content)
        self.assertEqual(SourceFile.objects.count(), 0)
        self.assertEqual(self.upload_files(), [])

        # Failed keys are not durable successes, so the same key may be retried.
        retry = self.post(key=key, kind='static', config={
            'separator': 'deformer',
            'separator_args': {'checkpoint': 's', 'mode': 4},
            'bitrate': 0,
            'parts': ['vocals'],
        })
        self.assertEqual(retry.status_code, 201, retry.content)
        self.assertEqual(SourceFile.objects.count(), 1)
        self.assertEqual(len(self.upload_files()), 1)

    def test_rejects_bad_files_keys_and_missing_profile(self):
        missing_key = self.post(key='   ')
        self.assertEqual(missing_key.status_code, 400)
        wrong_type = self.post(filename='notes.txt', data=b'not audio', content_type='text/plain')
        self.assertEqual(wrong_type.status_code, 400, wrong_type.content)
        bad_content = self.post(filename='fake.wav', data=b'not audio', content_type='audio/wav')
        self.assertEqual(bad_content.status_code, 400, bad_content.content)
        self.assertEqual(SourceFile.objects.count(), 0)
        self.assertEqual(self.upload_files(), [])
        bad_json = self.client.post('/api/batch/items/', {
            'idempotency_key': str(uuid.uuid4()),
            'kind': 'dynamic',
            'config': '{not json',
            'file': SimpleUploadedFile('song.wav', wav_bytes(), content_type='audio/wav'),
        }, format='multipart')
        self.assertEqual(bad_json.status_code, 400)
        self.assertEqual(self.upload_files(), [])

        RenderQueue.objects.update(profile={})
        unavailable = self.post()
        self.assertEqual(unavailable.status_code, 503, unavailable.content)
        self.assertEqual(SourceFile.objects.count(), 0)
        self.assertEqual(self.upload_files(), [])

    def test_dereverb_batch_requires_explicit_isolated_input(self):
        response = self.post(kind='dynamic', config={
            'separator': sf.DEREVERB,
            'separator_args': {'quality': 'medium', 'input': 'isolated'},
            'bitrate': 0,
        })
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(DynamicMix.objects.get().separator_args['input'], 'isolated')
        self.assertEqual(RenderJob.objects.get().specification['separator'], sf.DEREVERB)

        explicit_rejected = self.post(kind='dynamic', config={
            'separator': sf.DEREVERB,
            'separator_args': {'quality': 'medium', 'input': f'static/{uuid.uuid4()}'},
            'bitrate': 0,
        })
        self.assertEqual(explicit_rejected.status_code, 400, explicit_rejected.content)
        missing = self.post(kind='dynamic', config={
            'separator': sf.DEREVERB,
            'separator_args': {'quality': 'medium'},
            'bitrate': 0,
        })
        self.assertEqual(missing.status_code, 400, missing.content)
        self.assertEqual(SourceFile.objects.count(), 1)
        self.assertEqual(len(self.upload_files()), 1)
