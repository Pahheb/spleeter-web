import os
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from . import local_folder
from .models import (DynamicMix, DynamicMixStem, SourceFile, SourceTrack,
                     StaticMix, TaskStatus)


class LocalFolderTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.media = self.base / 'media'
        self.host_root = self.base / 'host-separate'
        self.media.mkdir()
        self.host_root.mkdir()
        overrides = override_settings(
            MEDIA_ROOT=str(self.media),
            DEFAULT_FILE_STORAGE='api.storage.FileSystemStorage',
        )
        overrides.enable()
        self.addCleanup(overrides.disable)
        self.client = APIClient()
        self.env = patch.dict(os.environ, {
            'LOCAL_FOLDER_HELPER_URL': 'http://127.0.0.1:18765',
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def track(self):
        return SourceTrack.objects.create(source_file=SourceFile.objects.create(),
                                          artist='Test', title='Song')

    def write(self, relative, content=b'audio'):
        path = self.media / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def static_mix(self, status=TaskStatus.DONE, relative=None, write=True):
        mix = StaticMix.objects.create(
            source_track=self.track(),
            status=status,
            selected_parts='vocals',
            vocals=True,
            drums=False,
            bass=False,
            other=False,
        )
        name = relative or f'separate/{mix.id}/song.wav'
        if write:
            self.write(name)
        mix.file.name = name
        mix.save(update_fields=['file'])
        return mix

    def dynamic_mix(self, status=TaskStatus.DONE, files=None, additional=None):
        mix = DynamicMix.objects.create(source_track=self.track(), status=status)
        files = files if files is not None else {
            'vocals_file': f'separate/{mix.id}/vocals.wav',
            'drums_file': f'separate/{mix.id}/drums.wav',
        }
        for field, name in files.items():
            if name:
                self.write(name)
            setattr(mix, field, name)
        mix.save()
        for name, relative in (additional or {}).items():
            if relative:
                self.write(relative)
            DynamicMixStem.objects.create(mix=mix, name=name, file=relative)
        return mix

    def info(self, kind, mix):
        return self.client.get(f'/api/local-folder/{kind}/{mix.id}/')

    def test_config_disabled_by_default_and_invalid_settings_hidden(self):
        with patch.dict(os.environ, {}, clear=False):
            for key in local_folder.LOCAL_FOLDER_CONFIG_ENV:
                os.environ.pop(key, None)
            self.assertEqual(self.client.get('/api/local-folder/').json(), {'available': False})
            mix = self.static_mix()
            self.assertEqual(self.info('static', mix).status_code, 404)
            for values in (
                {'LOCAL_FOLDER_HELPER_URL': 'http://example.com:18765'},
                {'LOCAL_FOLDER_HELPER_URL': 'http://127.0.0.1:18765/path'},
            ):
                os.environ.update(values)
                self.assertEqual(self.client.get('/api/local-folder/').json(), {'available': False})
                self.assertEqual(self.info('static', mix).status_code, 404)
                for key in local_folder.LOCAL_FOLDER_CONFIG_ENV:
                    os.environ.pop(key, None)

    def test_cloud_storage_hides_folder_action(self):
        with patch.object(local_folder, 'storage_is_local', return_value=False):
            self.assertEqual(self.client.get('/api/local-folder/').json(), {'available': False})
            mix = self.static_mix()
            self.assertEqual(self.info('static', mix).status_code, 404)

    def test_config_returns_only_nonsecret_helper_url_without_caching(self):
        response = self.client.get('/api/local-folder/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            'available': True,
            'helper_url': 'http://127.0.0.1:18765',
        })
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertNotIn('token', response.json())
        self.assertNotIn('path', response.json())

    def test_remote_unauthenticated_requests_never_receive_credentials_or_host_paths(self):
        config = self.client.get(
            '/api/local-folder/', REMOTE_ADDR='203.0.113.9', HTTP_ORIGIN='https://untrusted.example')
        self.assertEqual(config.status_code, 200)
        self.assertEqual(config['Cache-Control'], 'no-store')
        self.assertNotIn('token', config.json())
        self.assertNotIn('path', config.json())

        mix = self.static_mix()
        (self.host_root / str(mix.id)).mkdir()
        info = self.client.get(
            f'/api/local-folder/static/{mix.id}/',
            REMOTE_ADDR='203.0.113.9', HTTP_ORIGIN='https://untrusted.example')
        self.assertEqual(info.status_code, 200, info.content)
        self.assertEqual(info['Cache-Control'], 'no-store')
        self.assertEqual(info.json(), {
            'available': True,
            'folder': str(mix.id),
            'relative_path': f'separate/{mix.id}',
        })
        self.assertNotIn(str(self.host_root), info.content.decode('utf-8'))
        self.assertNotIn('token', info.content.decode('utf-8'))

    def test_eligible_static_and_dynamic_with_additional_stems(self):
        static = self.static_mix()
        (self.host_root / str(static.id)).mkdir()
        response = self.info('static', static)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {
            'available': True,
            'folder': str(static.id),
            'relative_path': f'separate/{static.id}',
        })

        dynamic = self.dynamic_mix()
        isolated = f'separate/{dynamic.id}/isolated.wav'
        self.write(isolated)
        DynamicMixStem.objects.create(mix=dynamic, name='isolated', file=isolated)
        (self.host_root / str(dynamic.id)).mkdir()
        response = self.info('dynamic', dynamic)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['folder'], str(dynamic.id))
        self.assertEqual(response.json()['relative_path'], f'separate/{dynamic.id}')
        self.assertNotIn('path', response.json())

    def test_legacy_root_disagreeing_and_missing_outputs_are_ineligible(self):
        legacy = self.static_mix(relative='separate/legacy.mp3')
        self.assertEqual(self.info('static', legacy).status_code, 409)
        missing = self.static_mix(write=False)
        self.assertEqual(self.info('static', missing).status_code, 409)
        no_output = StaticMix.objects.create(
            source_track=self.track(), status=TaskStatus.DONE,
            selected_parts='vocals', vocals=True, drums=False, bass=False, other=False,
        )
        self.assertEqual(self.info('static', no_output).status_code, 409)

        disagreeing = DynamicMix.objects.create(source_track=self.track(), status=TaskStatus.DONE)
        first = f'separate/{disagreeing.id}/vocals.wav'
        other = f'separate/{uuid.uuid4()}/drums.wav'
        self.write(first)
        self.write(other)
        disagreeing.vocals_file.name = first
        disagreeing.drums_file.name = other
        disagreeing.save()
        self.assertEqual(self.info('dynamic', disagreeing).status_code, 409)

        missing_additional = self.dynamic_mix()
        DynamicMixStem.objects.create(
            mix=missing_additional, name='isolated',
            file=f'separate/{missing_additional.id}/absent.wav',
        )
        self.assertEqual(self.info('dynamic', missing_additional).status_code, 409)

        no_stems = DynamicMix.objects.create(source_track=self.track(), status=TaskStatus.DONE)
        self.assertEqual(self.info('dynamic', no_stems).status_code, 409)

    def test_unpublished_statuses_are_ineligible(self):
        for status in (TaskStatus.QUEUED, TaskStatus.IN_PROGRESS, TaskStatus.ERROR):
            mix = self.static_mix(status=status)
            response = self.info('static', mix)
            self.assertEqual(response.status_code, 409)
            self.assertFalse(response.json()['available'])

    def test_symlinks_are_ineligible(self):
        mix = self.static_mix(write=False)
        outside = self.base / 'outside'
        outside.mkdir()
        (outside / 'song.wav').write_bytes(b'audio')
        (self.media / 'separate').mkdir(parents=True, exist_ok=True)
        os.symlink(outside, self.media / 'separate' / str(mix.id), target_is_directory=True)
        self.assertEqual(self.info('static', mix).status_code, 409)

        file_mix = self.static_mix(write=False)
        target = self.write(f'separate/{file_mix.id}/real.wav')
        link = self.media / 'separate' / str(file_mix.id) / 'song.wav'
        os.symlink(target, link)
        file_mix.file.name = f'separate/{file_mix.id}/song.wav'
        file_mix.save(update_fields=['file'])
        self.assertEqual(self.info('static', file_mix).status_code, 409)

    def test_unknown_kind_and_missing_mix_are_rejected(self):
        mix = self.static_mix()
        self.assertEqual(self.info('other', mix).status_code, 404)
        self.assertEqual(self.client.get(f'/api/local-folder/static/{uuid.uuid4()}/').status_code, 404)
        self.assertEqual(self.client.get('/api/local-folder/static/not-a-uuid/').status_code, 404)
