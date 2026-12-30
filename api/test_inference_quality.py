from django.test import TestCase, override_settings
from django.core.files.base import ContentFile
from rest_framework.test import APIClient
from . import fission as sf, inference_quality as iq, render_queue as rq
from .models import RenderJob, SourceTrack, SourceFile
import uuid
import tempfile


@override_settings(DEFORMER_ENABLED=True, STEM_FISSION_ENABLED=True, DEFORMER_OVERLAP=.5)
class QualityRequests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        options = override_settings(MEDIA_ROOT=folder.name, DEFAULT_FILE_STORAGE='api.storage.FileSystemStorage')
        options.enable()
        self.addCleanup(options.disable)
        self.client = APIClient()
        self.track = SourceTrack.objects.create(source_file=SourceFile.objects.create(
            file=ContentFile(b'original', name='quality.wav')))
        self.profile = dict(env={}, cache=False, precision={'deformer': dict(default='fp16')}, fission=['bf16', 'fp32'])
        rq.recover(uuid.uuid4(), self.profile)

    def post(self, model, args, status=400, kind='dynamic'):
        body = dict(source_track=str(self.track.id), separator=model, bitrate=0, separator_args=args)
        if kind == 'static':
            body['parts'] = ['bass']
        response = self.client.post(f'/api/mix/{kind}/', body, format='json')
        self.assertEqual(response.status_code, status, response.content)
        if status == 201:
            return RenderJob.objects.get(id=response.json()['render']['id'])

    def test_api_gates(self):
        for kind in ('static', 'dynamic'):
            for model, args in [('deformer', dict(checkpoint='s', mode=4, overlap=.375)),
                                ('htdemucs', dict(random_shifts=3)), ('htdemucs_ft', dict(random_shifts=True)),
                                ('spleeter', dict(overlap=.5)), ('bs_roformer', dict(overlap=.25)),
                                ('bs_roformer', dict(stride=281600)), (sf.SMALL, dict(refinement_passes=1)),
                                (sf.LARGE, dict(overlap=.75, refinement_passes=1)),
                                (sf.LARGE, dict(overlap=.5, refinement_passes=2)),
                                (sf.SMALL, dict(quality='medium', overlap=.5))]:
                self.post(model, args, kind=kind)

    def test_canonical(self):
        job = self.post(sf.LARGE, dict(overlap=.5, refinement_passes=3), 201)
        self.assertEqual(job.specification['quality']['passes'], 3)
        self.post(sf.LARGE, dict(quality='high'))
        self.post('bs_roformer', dict(random_shifts=0), 201)
        self.post('bs_roformer', dict(overlap=.5))
        self.assertEqual(self.post('htdemucs_ft', dict(random_shifts=2), 201).specification['quality']['shifts'], 2)

    def test_frozen(self):
        caps = self.client.get('/api/models/').json()['quality']
        self.assertEqual(caps['deformer']['s']['overlaps'], [.5])
        self.assertEqual(caps[sf.LARGE]['presets']['highest']['refinement_passes'], 3)
        job = self.post('deformer', dict(checkpoint='s', mode=4), 201)
        with override_settings(DEFORMER_OVERLAP=.25):
            rq.recover(uuid.uuid4(), dict(env={}))
            job.refresh_from_db()
            self.assertEqual(job.specification['quality']['stride'], 88200)
            self.assertEqual(job.specification['resolved_precision'], 'fp16')
            self.assertEqual(iq.choices('deformer', 's')['default_overlap'], .25)


import os
from unittest import skipUnless
from django.test import SimpleTestCase


@skipUnless(os.getenv('SEPARATION_AUDIO_TESTS') == '1', 'requires torch')
class WindowTests(SimpleTestCase):
    def test_bs_candidates(self):
        import numpy as np
        from types import SimpleNamespace
        from .separators.bs_roformer_separator import BSRoformerSeparator
        adapter = BSRoformerSeparator(cpu_separation=True)
        adapter.config = SimpleNamespace(
            model=SimpleNamespace(stereo=True, stft_hop_length=8),
            inference=SimpleNamespace(dim_t=11, num_overlap=2, batch_size=3),
            training=SimpleNamespace(instruments=['vocals']))
        for fraction in iq.CANDIDATES:
            adapter.overlap_fraction = fraction
            for frames in (1, 39, 40, 41, 79, 80, 81, 159, 160, 161, 397):
                signal = np.linspace(-1, 1, frames, dtype='float32')[None]
                result = adapter.demix(signal, lambda x: x[:, None])['vocals']
                np.testing.assert_allclose(result, np.repeat(signal, 2, axis=0), atol=3e-7)

    @skipUnless(os.getenv('DEFORMER_AUDIO_TESTS') == '1', 'requires DeFormer')
    def test_deformer_candidates(self):
        import torch
        from types import SimpleNamespace
        from deformer import Separator
        from .separators.deformer_separator import checkpointed_separator

        class Identity(torch.nn.Module):
            cfg = SimpleNamespace(segment_samples=80, sources=['vocals'], sample_rate=44100)
            def __init__(self):
                super().__init__()
                self.marker = torch.nn.Parameter(torch.zeros(1))

            def forward(self, wave):
                return wave[:, None]

        class Session:
            def begin(self, result, counter, **plan):
                self.starts = plan['starts']
                return 0

            def boundary(self):
                pass

            def commit(self, result, counter, done):
                if done == len(self.starts):
                    assert (counter > 0).all()

        for fraction in iq.CANDIDATES:
            engine = Separator(Identity(), overlap=fraction, batch_size=3)
            adapter = checkpointed_separator(engine, Session())
            for frames in (1, 39, 79, 80, 81, 159, 160, 161, 397):
                signal = torch.linspace(-1, 1, frames).repeat(2, 1)
                result = adapter.separate_tensor(signal)
                self.assertTrue(torch.equal(result, engine.separate_tensor(signal)))
                torch.testing.assert_close(result[0], signal, atol=3e-7, rtol=0)

    @skipUnless(os.getenv('STEM_FISSION_AUDIO_TESTS') == '1', 'requires official runtime')
    def test_refinement_continuation(self):
        from pathlib import Path
        import torch
        from types import SimpleNamespace
        from stem_fission.separator import Separator
        from .separators.stem_fission_separator import refinement
        calls = []
        def estimate(data, residuals, embedding):
            calls.append(embedding)
            out = data.clone()
            out[:, 0] += .1 * embedding
            return out
        net = SimpleNamespace(outputs=2, adapters=[lambda x: x], pass_embedding=[1, 2, 3],
                              config=SimpleNamespace(strides=(), stems=1), _estimate=estimate)
        signal = torch.randn(1, 2, 123)
        expected = Separator.forward(net, signal, signal, 3)
        for pause in (1, 2):
            calls.clear()
            with tempfile.TemporaryDirectory() as root:
                def boundary():
                    if len(calls) == pause:
                        raise rq.Interrupted()
                session = SimpleNamespace(identity={'test': 42}, folder=Path(root), boundary=boundary)
                with self.assertRaises(rq.Interrupted):
                    refinement(net, signal, signal, 3, session, 4, 0)
                session.boundary = lambda: None
                actual = refinement(net, signal, signal, 3, session, 4, 0)
                self.assertEqual(calls, [1, 2, 3])
                self.assertTrue(torch.equal(actual, expected))
                session.identity['test'] = 1
                self.assertRaises(rq.Incompatible, refinement, net, signal, signal, 3, session, 4, 0)
