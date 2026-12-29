import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, Mock, patch

from .devices import backend, requested, resolve


class DeviceTests(TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_precedence(self):
        self.assertEqual(requested('htdemucs', True), 'cpu')
        self.assertEqual(requested('htdemucs', False), 'cuda')
        os.environ['SEPARATION_DEVICE'] = 'rocm'
        self.assertEqual(requested('bs_roformer_6s', True), 'rocm')
        self.assertEqual(requested('spleeter_5stems', False), 'cpu')
        os.environ['DEMUCS_DEVICE'] = 'cpu'
        self.assertEqual(requested('mdx_extra', False), 'cpu')
        os.environ['BS_ROFORMER_DEVICE'] = 'invalid'
        with self.assertRaises(ValueError):
            requested('bs_roformer', True)

    def test_missing_gpu(self):
        torch = SimpleNamespace(version=SimpleNamespace(hip='7', cuda=None),
                                cuda=SimpleNamespace(is_available=lambda: False))
        with patch.dict('sys.modules', torch=torch):
            self.assertEqual(backend(torch), 'rocm')
            self.assertEqual(resolve('auto'), 'cpu')
            with self.assertRaisesRegex(RuntimeError, 'rocm'):
                resolve('rocm')
            torch.version = SimpleNamespace(hip=None, cuda='12')
            self.assertEqual(backend(torch), 'cuda')

    def test_operator_failure(self):
        torch = MagicMock()
        torch.version.hip = '7'
        torch.version.cuda = None
        torch.cuda.is_available.return_value = True
        with patch.dict('sys.modules', torch=torch), patch('api.devices.probe', side_effect=RuntimeError('FFT')):
            with self.assertLogs('api.devices', level='WARNING') as logs:
                self.assertEqual(resolve('auto'), 'cpu')
            self.assertIn('FFT', ' '.join(logs.output))
            with self.assertRaisesRegex(RuntimeError, 'rocm.*FFT'):
                resolve('rocm')
            with self.assertRaisesRegex(RuntimeError, 'cuda'):
                resolve('cuda')
            self.assertEqual(resolve('cpu'), 'cpu')

    def test_model_overrides(self):
        with patch.dict(os.environ, {'SEPARATION_DEVICE': 'rocm', 'DEFORMER_DEVICE': 'cpu',
                                     'BS_ROFORMER_DEVICE': 'auto', 'SPLEETER_DEVICE': 'rocm'}, clear=True):
            self.assertEqual(requested('deformer', False), 'cpu')
            self.assertEqual(requested('bs_roformer', True), 'auto')
            self.assertEqual(requested('hdemucs_mmi', True), 'rocm')
            with self.assertRaisesRegex(ValueError, 'Estimator'):
                requested('spleeter', True)


@skipUnless(os.getenv('SEPARATION_AUDIO_TESTS') == '1', 'requires local ML runtimes')
class ModelAudioTests(TestCase):
    def test_spectral_input_and_accumulation(self):
        import numpy as np
        from .separators.bs_roformer_separator import BSRoformerSeparator

        separator = BSRoformerSeparator(cpu_separation=True)
        separator.config = SimpleNamespace(
            model=SimpleNamespace(stereo=True, stft_hop_length=4),
            inference=SimpleNamespace(dim_t=9, num_overlap=2, batch_size=1),
            training=SimpleNamespace(instruments=['vocals', 'other']))

        def identity(batch):
            self.assertEqual(batch.shape[1], 2)
            return batch[:, None].expand(-1, 2, -1, -1)

        mono = np.linspace(-0.2, 0.2, 14, dtype=np.float32)
        stereo = np.stack((mono, -mono))
        for data in (mono, mono[None], stereo, np.tile(stereo, (1, 5))):
            output = separator.demix(data, identity)
            for result in output.values():
                np.testing.assert_allclose(result, np.broadcast_to(data, (2, data.shape[-1])), atol=1e-6)

    def test_demucs_silence(self):
        import torch
        from .separators.demucs_separator import DemucsSeparator
        separator = DemucsSeparator()
        with patch('api.separators.demucs_separator.apply_model') as apply:
            apply.return_value = torch.zeros(1, 4, 2, 100)
            result = separator.infer(Mock(), torch.zeros(2, 100))
            self.assertTrue(torch.isfinite(apply.call_args.args[1]).all())
            self.assertTrue(torch.isfinite(result).all())
