import os
from unittest import skipUnless
from unittest.mock import patch
from django.test import SimpleTestCase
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
        import tempfile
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
