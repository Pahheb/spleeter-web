import hashlib
import io
import os
import struct
import tempfile
import subprocess
import uuid
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch, MagicMock

from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from . import exports, recovery, stems, tasks, render_worker, render_queue
from .models import SourceTrack, SourceFile, StaticMix, DynamicMix, TaskStatus
from .separators import deformer_separator as adapter


def write_audio(path):
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((2, 2, 44100, 0, 'NONE', 'uncompressed'))
        audio.writeframes(bytes(4410 * 4))


class StemTests(TestCase):
    def test_partitions(self):
        for mode, keys in stems.MODES.items():
            groups = stems.groups(mode)
            self.assertEqual(set(keys), set(groups))
            self.assertCountEqual([p for group in groups.values() for p in group], stems.NATIVE)
        self.assertEqual(stems.groups(6)['guitar'], ('ac_guitar', 'e_guitar'))
        self.assertIn('piano', stems.groups(4)['other'])

    def test_cache(self):
        data = b'test model'
        response = MagicMock()
        response.__enter__.return_value.iter_content.return_value = [data]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(adapter.FILES, s=(len(data), hashlib.sha256(data).hexdigest())), \
                patch.object(adapter.requests, 'get', return_value=response) as get:
            root = Path(tmp)
            with patch.dict(os.environ, DEFORMER_OFFLINE='0'):
                path = adapter.checkpoint('s', root)
            partial = path.with_name('.deformer_s.pt.interrupted.part')
            partial.write_bytes(b'partial')
            with patch.dict(os.environ, DEFORMER_OFFLINE='1'):
                self.assertEqual(adapter.checkpoint('s', root), path)
                self.assertFalse(partial.exists())
                with self.assertRaises(FileNotFoundError):
                    adapter.checkpoint('m', root)
                path.write_bytes(b'broken')
                with self.assertRaises(ValueError):
                    adapter.checkpoint('s', root)
            get.assert_called_once()

    def test_legacy_recovery(self):
        for name in ['spleeter', 'bs_roformer_6s', 'htdemucs,0 shifts']:
            parsed = recovery.parse_mix_filename(f'Artist - Song (vocals) [WAV,{name}].wav')
            self.assertEqual(parsed['separator'], name.split(',')[0])


@override_settings(DEFORMER_ENABLED=True)
class MixTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = override_settings(MEDIA_ROOT=directory.name, DEFAULT_FILE_STORAGE='api.storage.FileSystemStorage')
        settings.enable()
        self.addCleanup(settings.disable)
        session = patch.object(render_worker, 'session', uuid.uuid4())
        session.start()
        self.addCleanup(session.stop)
        private = patch.dict(os.environ, RENDER_CHECKPOINT_DIR=directory.name)
        private.start()
        self.addCleanup(private.stop)
        render_queue.recover(render_worker.session, render_queue.worker_profile())
        self.client = APIClient()
        file = SourceFile.objects.create(file=ContentFile(b'input', name='track.wav'))
        self.track = SourceTrack.objects.create(source_file=file, artist='Artist', title='Track')
        self.payload = dict(source_track=str(self.track.id), separator='deformer', bitrate=0,
                            separator_args=dict(checkpoint='s', mode=12))

    def submit(self, kind, expected=201, **kwargs):
        with patch.object(getattr(tasks, 'create_' + kind + '_mix'), 'apply_async') as enqueue:
            response = self.client.post(f'/api/mix/{kind}/', dict(self.payload, **kwargs), format='json')
            self.assertEqual(response.status_code, expected, response.content)
            enqueue.assert_not_called()
            return response.json()

    def execute(self, result):
        args = render_queue.reserve(render_worker.session, 1)
        if args:
            self.assertEqual(args[0], result['render']['id'])
            tasks.render(*args)

    def test_precision_is_part_of_mix_identity(self):
        for kind in ('static', 'dynamic'):
            options = {'parts': ['vocals']} if kind == 'static' else {}
            default = self.submit(kind, **options)
            self.assertEqual(default['inference_precision'], 'auto')
            self.assertEqual(default['effective_precision'], '')
            for precision in ('fp16', 'fp32'):
                result = self.submit(kind, inference_precision=precision, **options)
                self.assertEqual(result['inference_precision'], precision)
                self.submit(kind, 400, inference_precision=precision, **options)
            self.submit(kind, 400, inference_precision='bf16', **options)

    def test_invalid(self):
        for selected in ([], ['other'], ['keys', 'keys'], list(stems.NATIVE)):
            self.submit('static', 400, parts=selected)
        self.submit('dynamic', 400, separator_args=dict(checkpoint='../x', mode=4))
        self.submit('dynamic', 400, separator_args=dict(checkpoint='m', mode=4, overlap=1))
        with override_settings(DEFORMER_ENABLED=False):
            self.submit('dynamic', 400)

    def test_static(self):
        result = self.submit('static', parts=['sfx', 'ac_guitar'])
        self.submit('static', 400, parts=['ac_guitar', 'sfx'])
        self.submit('static', parts=['e_guitar'])
        mix = StaticMix.objects.get(pk=result['id'])
        mix.pk = None
        with self.assertRaises(IntegrityError), transaction.atomic():
            mix.save()
        with patch.object(tasks, 'run_separation', side_effect=lambda mix, src, dest, parts: write_audio(dest)):
            self.execute(result)
        parsed = recovery.parse_mix_dir(result['id'])
        self.assertEqual(parsed['parts'], ['ac_guitar', 'sfx'])
        self.assertEqual(parsed['separator_args']['mode'], 12)

    @override_settings(DEFORMER_ZFTURBO=True)
    def test_lowmem_selection(self):
        args = dict(checkpoint='s', mode=6)
        self.assertTrue(self.client.get('/api/models/').json()['zfturbo'])
        self.submit('dynamic', separator_args=args)
        self.submit('dynamic', 400, separator_args=dict(args, lowmem=False))
        self.submit('dynamic', 400, separator_args=dict(args, lowmem='true'))
        args.update(lowmem=True)
        for kind, options in [('dynamic', {}), ('static', dict(parts=['vocals']))]:
            result = self.submit(kind, separator_args=args, **options)
            self.submit(kind, 400, separator_args=args, **options)
            recovered = recovery.parse_mix_suffix('WAV,' + stems.suffix(result['separator_args']))
            self.assertEqual(recovered['separator_args'], dict(args, overlap=0.5))
        with override_settings(DEFORMER_ZFTURBO=False):
            self.assertFalse(self.client.get('/api/models/').json()['zfturbo'])
            self.submit('dynamic', 400, separator_args=dict(args, mode=4))

    def test_variants(self):
        for checkpoint in stems.CHECKPOINTS:
            for mode in stems.MODES:
                args = dict(checkpoint=checkpoint, mode=mode)
                self.submit('dynamic', separator_args=args)
                self.submit('dynamic', 400, separator_args=dict(mode=mode, checkpoint=checkpoint, overlap=0.5))
        self.submit('static', separator='bs_roformer_6s', separator_args={}, vocals=False, other=False,
                    drums=False, bass=False, piano=False, guitar=True)

    def test_pause_during_encoding_and_publish(self):
        result = self.submit('static', parts=['vocals'])
        mix = StaticMix.objects.get(pk=result['id'])

        def finish_encoding(obj, src, dest, parts):
            write_audio(dest)
            render_queue.control(mix.render.id, 'pause')

        with patch.object(tasks, 'run_separation', side_effect=finish_encoding):
            self.execute(result)
        mix.refresh_from_db()
        self.assertEqual(mix.render.status, 'Paused')
        self.assertFalse(mix.file)
        render_queue.control(mix.render.id, 'resume')
        with patch.object(tasks, 'run_separation', side_effect=lambda mix, src, dest, parts: write_audio(dest)):
            self.execute(result)
        mix.refresh_from_db()
        self.assertEqual(mix.render.status, 'Completed')
        self.assertTrue(Path(mix.file.path).is_file())

    def test_changed_source_blocks_inference(self):
        result = self.submit('dynamic')
        Path(self.track.source_file.file.path).write_bytes(b'different recording')
        with patch.object(tasks, 'run_separation') as inference:
            self.execute(result)
        inference.assert_not_called()
        job = DynamicMix.objects.get(pk=result['id']).render
        self.assertTrue(job.restart_required)
        self.assertIn('Source audio changed', job.error)

    def test_dynamic(self):
        result = self.submit('dynamic')
        def render(mix, source, output, parts):
            for part in stems.NATIVE:
                write_audio(output / (part + '.wav'))
        with patch.object(tasks, 'run_separation', side_effect=render):
            self.execute(result)
        obj = DynamicMix.objects.get(pk=result['id'])
        self.assertEqual(obj.status, TaskStatus.DONE, obj.error)
        url = '/api/mix/dynamic/' + result['id'] + '/'
        response = self.client.get(url).json()
        self.assertCountEqual(response['stem_urls'], stems.NATIVE)
        self.assertFalse(response['other_url'])
        parsed = recovery.parse_mix_dir(result['id'])
        self.assertEqual(parsed['parts'], list(stems.NATIVE))
        archive = self.client.get(url + 'stems.zip')
        with zipfile.ZipFile(io.BytesIO(b''.join(archive.streaming_content))) as zipped:
            self.assertCountEqual(zipped.namelist(), [p + '.wav' for p in stems.NATIVE])
        gains = dict.fromkeys(stems.NATIVE, 0.5)
        export = self.client.post(url + 'export/', {'gains': gains}, format='json')
        self.assertEqual(export.status_code, 200)
        self.assertTrue(b''.join(export.streaming_content).startswith(b'RIFF'))
        gains['invalid'] = 1
        self.assertEqual(self.client.post(url+'export/', {'gains': gains}, format='json').status_code, 400)
        paths = [Path(f.path) for f in obj.stem_files().values()]
        obj.delete()
        self.assertFalse(any(path.exists() for path in paths))

    def test_grouped_float_exports(self):
        for mode in (4, 6):
            parts = stems.MODES[mode]
            result = self.submit('dynamic', separator_args=dict(checkpoint='s', mode=mode))

            def render(mix, source, output, selected):
                for part in parts:
                    with wave.open(str(output / (part + '.wav')), 'wb') as audio:
                        audio.setparams((2, 2, 44100, 0, 'NONE', 'uncompressed'))
                        audio.writeframes(struct.pack('<hh', 24576, -12288) * 100)

            with patch.object(tasks, 'run_separation', side_effect=render):
                self.execute(result)
            gains = {key: float(key in ('vocals', 'other')) for key in parts}
            url = '/api/mix/dynamic/' + result['id'] + '/export/'
            response = self.client.post(url, {'gains': gains}, format='json')
            self.assertEqual(response.status_code, 200)
            raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', '-', '-f', 'f32le', '-'],
                                          input=b''.join(response.streaming_content))
            self.assertEqual(raw, struct.pack('<ff', 1.5, -0.75) * 100)

    def test_encoded_exports(self):
        from django.core.files import File
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp, 'input.wav')
            write_audio(source)
            for ext, bitrate in [('flac', 1), ('mp3', 256)]:
                encoded = Path(tmp, 'input.' + ext)
                subprocess.run(['ffmpeg', '-v', 'error', '-i', str(source), str(encoded)], check=True)
                output = Path(tmp, 'mix.' + ext)
                with encoded.open('rb') as handle:
                    exports.render({'vocals': File(handle)}, {'vocals': 0.75}, bitrate, output)
                self.assertGreater(output.stat().st_size, 0)
                subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', str(output), '-f', 'null', '-'],
                               check=True)

    def test_import(self):
        from django.conf import settings
        folder = Path(settings.MEDIA_ROOT, settings.SEPARATE_DIR, str(uuid.uuid4()))
        folder.mkdir(parents=True)
        for part in stems.NATIVE:
            write_audio(folder / f'Artist - Song ({part}) [WAV,deformer,m,12s,overlap 0.5].wav')
        result = recovery.import_mix(dict(id=folder.name, track=dict(kind='track', id=str(self.track.id))))
        self.assertEqual(result['status'], 'imported', result)
        self.assertCountEqual(DynamicMix.objects.get().stem_urls(), stems.NATIVE)
        self.submit('dynamic', 400, separator_args=dict(checkpoint='m', mode=12))

    def test_legacy_null_duplicate(self):
        StaticMix.objects.create(source_track=self.track, separator='spleeter', bitrate=0, separator_args={},
                                 vocals=True, drums=False, bass=False, other=False)
        self.submit('static', 400, separator='spleeter', separator_args={}, parts=['vocals'])

    @override_settings(DEFAULT_FILE_STORAGE='django.core.files.storage.InMemoryStorage')
    def test_nonlocal(self):
        track = SourceTrack.objects.create(source_file=SourceFile.objects.create(
            file=ContentFile(b'original', name='remote.wav')), artist='Remote', title='Song')
        result = self.submit('dynamic', source_track=str(track.id), separator_args=dict(checkpoint='s', mode=6))

        def render(mix, source, output, parts):
            self.assertEqual(source.read_bytes(), b'original')
            for name in stems.MODES[6]:
                write_audio(output / (name + '.wav'))

        with patch.object(tasks, 'run_separation', side_effect=render):
            self.execute(result)
        mix = DynamicMix.objects.get(pk=result['id'])
        self.assertEqual(mix.status, TaskStatus.DONE, mix.error)
        self.assertCountEqual(mix.stem_urls(), stems.MODES[6])
        with mix.other_file.open() as handle:
            self.assertEqual(handle.read(4), b'RIFF')

    def test_cancelled_and_failed(self):
        result = self.submit('dynamic')
        with patch.object(tasks, 'run_separation', side_effect=RuntimeError('test error')):
            self.execute(result)
        self.assertEqual(DynamicMix.objects.get().error, 'test error')
        DynamicMix.objects.all().delete()
        with patch.object(tasks, 'run_separation') as inference:
            self.execute(result)
            inference.assert_not_called()
