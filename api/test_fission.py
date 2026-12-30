import os
from unittest import skipUnless
from unittest.mock import patch

import tempfile
import uuid
from pathlib import Path
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from . import render_queue as rq, recovery
from .models import RenderQueue, SourceTrack, SourceFile, DynamicMix, StaticMix, RenderJob, TaskStatus

from . import fission as sf


class PlanTests(SimpleTestCase):
    def test_quality(self):
        for key in sf.MODELS:
            for quality in sf.presets(key):
                cfg = sf.plan(key, {'quality': quality, **({'input': 'isolated'} if key == sf.DEREVERB else {})}, ['vocals'])
                self.assertEqual(cfg['stride'], 88200 if quality == 'highest' else 176400)
                self.assertEqual(cfg['passes'], 3 if key == sf.LARGE and quality != 'medium' else 1)
        for args in ({'quality': 'high'}, {'stride': 1}, {'passes': 2}, {'overlap': 0.1}):
            with self.assertRaises(ValueError):
                sf.options(sf.SMALL, args)

    def test_dependencies(self):
        self.assertEqual(sf.plan(sf.SMALL, {}, ['bass'])['required'], list(sf.JOINT))
        bass = sf.plan(sf.LARGE, {}, ['bass'])
        self.assertEqual(bass['required'], ['bass'])
        self.assertEqual(len(bass['weights']), 2)
        self.assertEqual(len(sf.plan(sf.LARGE, {}, ['other'])['weights']), 4)
        self.assertRaises(ValueError, sf.options, sf.DEREVERB, {})

    def test_provision(self):
        import hashlib
        from .separators import fission_weights as weights
        data = b'weights'
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, STEM_FISSION_DIR=root,
                STEM_FISSION_OFFLINE='0'), patch.dict(weights.FILES, {'fixture.pt': (7, hashlib.sha256(data).hexdigest())}), \
                patch('requests.get') as get:
            reply = get.return_value.__enter__.return_value
            reply.iter_content.return_value = [data]
            path = weights.provision('fixture.pt')
            self.assertEqual(path.read_bytes(), data)
            os.environ['STEM_FISSION_OFFLINE'] = '1'
            self.assertEqual(weights.provision('fixture.pt'), path)
            path.write_bytes(b'corrupt')
            self.assertRaises(ValueError, weights.provision, 'fixture.pt')
            path.unlink()
            self.assertRaises(FileNotFoundError, weights.provision, 'fixture.pt')
            get.assert_called_once()
            stage = path.with_suffix('.part')
            stage.write_bytes(data)
            self.assertEqual(weights.provision('fixture.pt').read_bytes(), data)
            path.unlink()
            os.environ['STEM_FISSION_OFFLINE'] = '0'
            stage.write_bytes(data[:3])
            reply.status_code = 206
            reply.headers = {'Content-Range': 'bytes 3-6/7'}
            reply.iter_content.return_value = [data[3:]]
            self.assertEqual(weights.provision('fixture.pt').read_bytes(), data)
            self.assertEqual(get.call_args.kwargs['headers'], {'Range': 'bytes=3-'})


@skipUnless(os.getenv('STEM_FISSION_AUDIO_TESTS') == '1', 'optional official runtime')
class OfficialTests(SimpleTestCase):
    def test_pipeline(self):
        import torch
        from stem_fission import StemSeparator, MODELS, QUALITY
        from .separators.stem_fission_separator import checkpointed

        class Session:
            def begin(self, result, weight, **plan):
                self.done = 0
                return 0

            def boundary(self):
                pass

            def commit(self, result, weight, next_window):
                self.done += 1
                assert next_window == self.done

        encoder = torch.nn.Linear(1, 1)
        encoder.forward = lambda data: data
        for key, variant in sf.MODELS.items():
            spec = MODELS[variant]
            for quality in sf.presets(key):
                cfg = sf.plan(key, dict(quality=quality, **({'input': 'isolated'} if key == sf.DEREVERB else {})), spec.stems)
                self.assertEqual(set(cfg['weights']), {spec.encoder_weights, *spec.separator_weights.values()})
                self.assertEqual(QUALITY[quality][1], cfg['factor'])
                networks = {names: lambda x, features, passes, n=len(names):
                            torch.stack([x * ((i+1) / 10) for i in range(n)], 1)
                            for names in spec.separator_weights}
                settings = dict(residual=spec.residual, extend_edges=spec.extend_edges,
                                passes=cfg['passes'], overlap=cfg['factor'])
                ref = StemSeparator(encoder, networks, spec.stems, **settings)
                adapted = checkpointed(StemSeparator(encoder, networks, spec.stems, **settings), cfg, Session())
                for length, rate in ((1, 44100), (88201, 48000), (352800, 44100), (530003, 44100)):
                    wave = torch.randn(1, length)
                    actual = adapted.separate(wave, rate)
                    for name, value in ref.separate(wave, rate).items():
                        self.assertTrue(torch.equal(actual[name], value), (quality, length, name))


@override_settings(STEM_FISSION_ENABLED=True)
class QueueTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        env = patch.dict(os.environ, RENDER_CHECKPOINT_DIR=str(self.root/'jobs'), NATIVE_CACHE_DIR=str(self.root/'cache'))
        env.start()
        self.addCleanup(env.stop)
        settings = override_settings(MEDIA_ROOT=directory.name, DEFAULT_FILE_STORAGE='api.storage.FileSystemStorage')
        settings.enable()
        self.addCleanup(settings.disable)
        self.worker = uuid.uuid4()
        self.profile = dict(env={'SEPARATION_DEVICE': 'rocm'}, cache=True, fission=['bf16', 'fp32'])
        rq.recover(self.worker, self.profile)
        self.client = APIClient()
        self.track = SourceTrack.objects.create(artist='Artist', title='Song', source_file=SourceFile.objects.create(
            file=ContentFile(b'original', name='track.wav')))

    def submit(self, model, args=None, parts=None, expected=201, **kwargs):
        kind = 'static' if parts else 'dynamic'
        body = dict(source_track=str(self.track.id), separator=model, bitrate=kwargs.pop('bitrate', 0), separator_args=args or {}, **kwargs)
        if parts:
            body['parts'] = parts
        response = self.client.post(f'/api/mix/{kind}/', body, format='json')
        self.assertEqual(response.status_code, expected, response.content)
        if expected == 201:
            return RenderJob.objects.get(id=response.json()['render']['id'])

    def test_submit(self):
        with override_settings(STEM_FISSION_ENABLED=False):
            self.submit(sf.SMALL, expected=400)
        self.submit(sf.SMALL, inference_precision='fp16', expected=400)
        self.submit(sf.SMALL, {'quality': 'high'}, expected=400)
        job = self.submit(sf.SMALL, parts=['bass'])
        self.assertEqual(job.specification['resolved_precision'], 'bf16')
        self.assertEqual(job.specification['fission']['required'], list(sf.JOINT))
        self.submit(sf.SMALL, {'quality': 'medium'}, ['bass'], expected=400)
        self.submit(sf.SMALL, parts=['bass'], inference_precision='fp32')
        self.assertEqual(recovery.parse_mix_filename(job.static.formatted_name()+'.wav')['separator'], sf.SMALL)
        large = self.submit(sf.LARGE)
        self.assertEqual(large.specification['fission']['passes'], 3)
        self.assertEqual(large.specification['fission']['stride'], 88200)
        self.assertTrue(large.resumable)
        self.assertEqual(large.status, RenderJob.QUEUED)

    def test_vocal_input(self):
        parent = DynamicMix.objects.create(source_track=self.track, status=TaskStatus.DONE,
                                           vocals_file=ContentFile(b'vocals', name='vocals.wav'))
        other = SourceTrack.objects.create(source_file=SourceFile.objects.create())
        wrong = DynamicMix.objects.create(source_track=other, status=TaskStatus.DONE)
        self.submit(sf.DEREVERB, expected=400)
        self.submit(sf.DEREVERB, {'input': f'dynamic/{wrong.pk}'}, expected=400)
        self.submit(sf.DEREVERB, {'input': 'isolated'}, ['vocals'], expected=400)
        self.submit(sf.DEREVERB, {'input': 'isolated'})
        job = self.submit(sf.DEREVERB, {'input': f'dynamic/{parent.pk}'})
        self.assertEqual(job.specification['source'], rq.fingerprint(parent.vocals_file))
        self.assertEqual(job.dynamic.parts(), ('dry_vocals', 'reverb'))
        self.assertEqual(self.client.delete(f'/api/mix/dynamic/{parent.pk}/').status_code, 409)
        rq.control(job.id, 'cancel')
        self.assertTrue(Path(parent.vocals_file.path).exists())
        static = StaticMix.objects.create(source_track=self.track, status=TaskStatus.DONE,
            vocals=True, drums=False, bass=False, other=False, file=ContentFile(b'vocals', name='v.wav'))
        job = self.submit(sf.DEREVERB, {'input': f'static/{static.pk}'})
        parsed = recovery.parse_mix_filename('Artist - Song (reverb) ' + job.dynamic.formatted_suffix() + '.wav')
        self.assertEqual(parsed['separator_args'], job.dynamic.separator_args)

    @skipUnless(os.getenv('STEM_FISSION_AUDIO_TESTS') == '1', 'optional official runtime')
    def test_partial_cache_pause_recovery(self):
        import torch
        from stem_fission import StemSeparator
        from .checkpoints import Checkpoint, recover_files
        from .performance import Inference
        from .separators import stem_fission_separator as adapter
        from .native_cache import digest
        from . import stems
        path = self.track.source_file.file.path
        wave = torch.randn(2, 370000)
        calls = []

        def load(config, missing, *args):
            calls.append(missing)
            encoder = torch.nn.Linear(1, 1)
            encoder.forward = lambda data: data
            networks = {(name,): (lambda x, features, passes: (x * passes / 10).unsqueeze(1)) for name in missing}
            return StemSeparator(encoder, networks, missing, passes=config['passes'], overlap=config['factor'])

        sep = adapter.FissionSeparator(sf.LARGE, {}, 'cpu', 0, Inference('fp32'))
        with patch.object(adapter, 'decode', return_value=(wave, 44100)), patch.object(adapter, 'load', load):
            sep.sources(path, ['bass'])
            self.assertEqual(calls, [['bass']])
            job = self.submit(sf.LARGE, inference_precision='fp32')
            dispatch = rq.reserve(self.worker, 1)
            job = rq.claim(self.worker, *dispatch)
            sep.session = Checkpoint(job.attempt)
            old = sep.session.commit

            def pause(*args):
                rq.control(job.id, 'pause')
                old(*args)
            sep.session.commit = pause
            with self.assertRaises(rq.Interrupted):
                sep.sources(path, stems.BASE)
            self.assertEqual(calls[-1], ['vocals', 'drums'])
            rq.finish_attempt(job.attempt)
            for path_to_cache in self.root.glob('cache/**/*.f32'):
                path_to_cache.unlink()
            worker = uuid.uuid4()
            rq.recover(worker, self.profile)
            recover_files()
            job.refresh_from_db()
            self.assertEqual((job.reason, job.committed), ('manual', 1))
            self.assertIsNone(rq.claim(worker, *dispatch))
            rq.global_action('resume', str(RenderQueue.objects.get().generation))
            self.assertIsNone(rq.reserve(worker, 1))
            rq.control(job.id, 'resume')
            job = rq.claim(worker, *rq.reserve(worker, 1))
            sep.session = Checkpoint(job.attempt)
            results, _ = sep.sources(path, stems.BASE)
            self.assertEqual(calls[-1], ['vocals', 'drums'])
            self.assertTrue(torch.equal(results['other'], wave - sum(results[k] for k in sf.INSTRUMENTS)))
            self.assertEqual(job.specification['source'], digest(path))
            sep.session = None
            expected, _ = sep.sources(path, stems.BASE)
            self.assertEqual(calls[-1], ['bass'])
            for name in results:
                self.assertTrue(torch.equal(results[name], expected[name]))
            sep.sources(path, ['other'])
            self.assertEqual(len(calls), 4)
            # Highest and High both refine three times, but use different strides.
            # Medium and High share a stride, but use different pass counts.
            for quality, precision in [('high', 'fp32'), ('medium', 'fp32'), ('medium', 'bf16')]:
                alternate = adapter.FissionSeparator(sf.LARGE, {'quality': quality}, 'cpu', 0,
                                                     Inference(precision))
                alternate.sources(path, ['bass'])
                alternate.sources(path, ['bass'])
            self.assertEqual(calls[4:], [['bass']] * 3)

    @skipUnless(os.getenv('STEM_FISSION_AUDIO_TESTS') == '1', 'optional official runtime')
    def test_queue_publication_and_reuse(self):
        from .separators.stem_fission_separator import decode as decode_file
        import torch
        from stem_fission import StemSeparator
        from . import tasks, render_worker
        from .separators import stem_fission_separator as adapter
        from .performance import Inference
        wave = torch.randn(1, 20001) * .1
        calls = []

        def load(config, missing, *args):
            calls.append(config['model'])
            encoder = torch.nn.Linear(1, 1)
            encoder.forward = lambda data: data
            def forward(x, features, passes):
                return torch.stack([x * ((i+1)/10) for i in range(len(missing))], 1)
            return StemSeparator(encoder, {tuple(missing): forward}, missing,
                                 extend_edges=config['extend'], overlap=config['factor'])

        def inline(mix, source, destination, parts):
            from .checkpoints import Checkpoint
            sep = adapter.FissionSeparator(mix.separator, mix.separator_args, 'cpu', mix.bitrate, Inference('fp32'))
            sep.session = Checkpoint(mix._render_job.attempt)
            if parts:
                sep.create_static_mix(parts, source, destination)
            else:
                sep.separate_into_parts(source, destination)

        def execute(job):
            tasks.render(*rq.reserve(self.worker, 1))
            job.refresh_from_db()
            self.assertEqual(job.status, job.DONE, job.error)
            self.assertFalse(job.batches.exists())
            return job.target

        with patch.object(render_worker, 'session', self.worker), patch.object(tasks, 'run_separation', inline), \
                patch.object(adapter, 'load', load), patch.object(adapter, 'decode', return_value=(wave, 48000)):
            track = execute(self.submit(sf.SMALL, inference_precision='fp32'))
            self.assertEqual(set(track.stem_files()), set(sf.JOINT))
            vocals, rate = decode_file(track.vocals_file.path)
            self.assertEqual(rate, 48000)
            self.assertEqual(vocals.shape, (2, 20001))
            for bitrate in [1, 256]:
                static = execute(self.submit(sf.SMALL, parts=['bass'], bitrate=bitrate, inference_precision='fp32'))
                self.assertEqual(decode_file(static.file.path)[0].shape, (2, 20001))
            self.assertEqual(calls, ['v1-Small'])
            job = self.submit(sf.DEREVERB, {'input': f'dynamic/{track.pk}'}, inference_precision='fp32')
            result = execute(job)
            stems = result.stem_files()
            self.assertEqual(set(stems), {'dry_vocals', 'reverb'})
            self.assertTrue(torch.allclose(sum(decode_file(field.path)[0] for field in stems.values()),
                                           wave.expand(2, -1), atol=1e-7))
            self.assertEqual(self.client.get(f'/api/mix/dynamic/{result.pk}/stems.zip').status_code, 200)


@skipUnless(os.getenv('STEM_FISSION_AUDIO_TESTS') == '1', 'optional official runtime')
class RowTests(SimpleTestCase):
    def test_complete_sequences_and_halo(self):
        import torch
        from types import SimpleNamespace
        from stem_fission.separator import SpectralAttention, TransformerBlock, SeparatorConfig
        from .separators.stem_fission_separator import bounded_attention, limit_rows
        config = SeparatorConfig(stems=1, dim=64, heads=1, bands=16, spectral_dim=16,
                                 spectral_heads=2, feature_layers=1)
        conv = torch.nn.Conv2d(3, 5, kernel_size=3, padding=1)
        spectral = SpectralAttention(16, 2, 16, 33)
        axial = TransformerBlock(config, conv_kernel=9, bias_length=16)
        layers = torch.nn.ModuleList([conv, spectral, axial])
        args = [(torch.randn(1, 3, 97, 17),), (torch.randn(1, 19, 33, 16),),
                (torch.randn(19, 16, 64), torch.ones(16, 32, dtype=torch.complex64))]
        with torch.inference_mode():
            for param in layers.parameters():
                torch.nn.init.uniform_(param, -.1, .1)
            expected = [layer(*a) for layer, a in zip(layers, args)]
            limit_rows(SimpleNamespace(separators={'test': layers}), 128)
            with bounded_attention(1024):
                for layer, a, ref in zip(layers, args, expected):
                    torch.testing.assert_close(layer(*a), ref, atol=1e-6, rtol=1e-5)

    def test_interrupted_network_and_corruption(self):
        import torch
        from types import SimpleNamespace
        from stem_fission import StemSeparator
        from .separators.stem_fission_separator import network_boundary
        calls = []
        encoder = torch.nn.Linear(1, 1)
        encoder.forward = lambda data: data
        def forward(key):
            def run(x, features, passes):
                calls.append((key, passes))
                return (x * (sf.INSTRUMENTS.index(key) + 1)).unsqueeze(1)
            return run
        model = StemSeparator(encoder, {(k,): forward(k) for k in sf.INSTRUMENTS}, sf.INSTRUMENTS, passes=3)
        chunk = torch.randn(2, 44001)
        with tempfile.TemporaryDirectory() as folder, torch.inference_mode():
            def stop():
                if calls:
                    raise rq.Interrupted()
            session = SimpleNamespace(folder=Path(folder), boundary=stop)
            with self.assertRaises(rq.Interrupted):
                network_boundary(model, session, 7, chunk)
            session.boundary = lambda: None
            result = network_boundary(model, session, 7, chunk)
            self.assertEqual(calls, [(k, 3) for k in sf.INSTRUMENTS])
            self.assertTrue(torch.equal(result, model._separate_chunk(chunk)))
            path = next(Path(folder).glob('*.pending'))
            path.write_bytes(b'bad')
            with self.assertRaises(rq.Incompatible):
                network_boundary(model, session, 7, chunk)
