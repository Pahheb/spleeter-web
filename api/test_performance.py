"""Synthetic performance regressions, without network, GPU or model files."""
import os
from unittest import TestCase, skipUnless


class SettingsTests(TestCase):
    def test_deferred_youtube_imports(self):
        from unittest.mock import patch
        from django.core.exceptions import ValidationError
        from yt_dlp.utils import DownloadError
        from .validators import is_valid_youtube
        from .youtubedl import download_audio
        with patch('yt_dlp.YoutubeDL') as constructor:
            client = constructor.return_value.__enter__.return_value
            client.extract_info.side_effect = DownloadError('offline')
            with self.assertRaises(ValidationError):
                is_valid_youtube('https://example.invalid/')
            client.extract_info.side_effect = [{'duration': 1}, {'requested_downloads': [{'filepath': 'a.wav'}]}]
            self.assertEqual(download_audio('https://example.invalid/', 'a.%(ext)s'), 'a.wav')

    def test_isolated_settings(self):
        from unittest.mock import patch
        from .performance import Inference, positive
        with patch.dict(os.environ, {'DEFORMER_PRECISION': 'bf16'}, clear=True):
            self.assertEqual(Inference.read('DEFORMER').precision, 'bf16')
            self.assertEqual(Inference.read('BS_ROFORMER'), Inference())
            os.environ['DEFORMER_ATTENTION'] = 'bad'
            with self.assertRaises(ValueError):
                Inference.read('DEFORMER')
            os.environ['SLOTS'] = '0'
            with self.assertRaises(ValueError):
                positive('SLOTS', 1)


@skipUnless(os.getenv('SEPARATION_AUDIO_TESTS') == '1', 'requires worker libraries')
class PerformanceTests(TestCase):
    def test_selective_masks(self):
        import torch
        from .separators.bs_roformer import BSRoformer
        torch.manual_seed(0)
        model = BSRoformer(16, depth=1, heads=2, dim_head=8, stereo=True, num_stems=6,
                           stft_n_fft=64, stft_win_length=64, stft_hop_length=16,
                           freqs_per_bands=(8, 8, 8, 9)).eval()
        wave = torch.randn(2, 2, 1024)
        with torch.inference_mode():
            full = model(wave)
            for indices in ([3], [5, 1, 4]):
                partial = model(wave, stem_indices=indices)
                torch.testing.assert_close(partial, full[:, indices])

    def test_bs_groups(self):
        from .separators.bs_roformer_separator import BSRoformerSeparator
        separator = BSRoformerSeparator(cpu_separation=True)
        native = dict(bass=1, drums=2, other=4, vocals=8, guitar=16, piano=32)
        for mode, expected in [('4stem', 52), ('5stem_piano', 20), ('5stem_guitar', 36), ('6stem', 4)]:
            separator.stem_mode = mode
            full = separator._get_output_stems(native)
            self.assertEqual(full['other'], expected)
            self.assertEqual(sum(full.values()), 63)
            subset = {name: native[name] for name in separator._groups()['other']}
            self.assertEqual(separator._get_output_stems(subset, {'other': True}), {'other': expected})

    def test_compilation_is_opt_in(self):
        from unittest.mock import patch
        from .separators.bs_roformer_separator import BSRoformerSeparator
        with patch.dict(os.environ, {'BS_ROFORMER_COMPILE': 'transformer'}):
            with self.assertRaisesRegex(ValueError, 'reference FP32 ROCm'):
                BSRoformerSeparator(cpu_separation=True)
        with patch.dict(os.environ, {'BS_ROFORMER_COMPILE': 'full'}):
            with self.assertRaisesRegex(ValueError, 'off or transformer'):
                BSRoformerSeparator(cpu_separation=True)

    def test_interleaved_rotation(self):
        import torch
        from rotary_embedding_torch import RotaryEmbedding
        from .separators.rotary import rotate_bs
        embedding = RotaryEmbedding(dim=64)
        with torch.inference_mode():
            for n in (62, 1101, 62):
                x = torch.randn(1, n, 3, 4, 64)
                q, k, _ = x.permute(2, 0, 3, 1, 4)
                for dtype in (torch.float32, torch.float16, torch.bfloat16):
                    q1, k1 = q.to(dtype), k.to(dtype)
                    expected = [embedding.rotate_queries_or_keys(t.float()).to(dtype) for t in (q1, k1)]
                    for a, b in zip(rotate_bs(embedding, q1, k1), expected):
                        torch.testing.assert_close(a, b)

    def test_quality(self):
        import numpy as np
        from .quality import compare
        ref = np.random.default_rng(42).standard_normal((2, 135701)).astype('float32')
        same = compare(ref, ref)
        self.assertEqual(same['max_abs'], 0)
        self.assertEqual(same['spectral_l2'], 0)
        self.assertEqual(same['max_error_step'], 0)
        changed = np.zeros_like(ref)
        changed[0, 2048 * 64:] = .5
        jump = compare(changed, np.zeros_like(ref))
        self.assertEqual(jump['max_error_step'], .5)
        self.assertAlmostEqual(jump['max_dc_error'], changed[0].mean(), places=6)
        self.assertEqual(jump['reference_rms'], 0)
        self.assertIsNone(same['ser_db'])
        half = compare(ref * .5, ref, ref)
        self.assertAlmostEqual(half['relative_l2'], .5)
        self.assertAlmostEqual(half['spectral_l2'], .5)
        self.assertAlmostEqual(half['ser_db'], 6.0206, places=4)
        self.assertEqual(compare(ref * 0, ref * 0)['rms'], 0.)
        with self.assertRaises(ValueError):
            compare(ref[:, :-1], ref)
        ref[0, 0] = np.nan
        with self.assertRaises(ValueError):
            compare(ref, ref)

    def test_backend_scope(self):
        import torch
        from .performance import Inference
        state = torch.backends.cuda.flash_sdp_enabled()
        with Inference(attention='math').kernels('cpu'):
            self.assertFalse(torch.backends.cuda.flash_sdp_enabled())
        self.assertEqual(torch.backends.cuda.flash_sdp_enabled(), state)
        with self.assertRaises(ValueError):
            with Inference(attention='ck').kernels('cpu'):
                pass

    def test_tiled_policy_keeps_cpu_and_masks_native(self):
        import torch
        from .separators.attention_policy import TiledAttention
        q = torch.randn(1, 2, 67, 64)
        call = torch.nn.functional.scaled_dot_product_attention
        kwargs = dict(attn_mask=torch.randn(67, 67), scale=.2)
        reference = call(q, q, q, **kwargs)
        with torch.inference_mode(), TiledAttention() as policy:
            torch.testing.assert_close(call(q, q, q, **kwargs), reference)
        self.assertEqual((policy.calls, policy.fallbacks), (0, 1))

    @skipUnless(os.getenv('TILED_HIP_TESTS') == '1', 'requires ROCm with Triton')
    def test_tiled_hip(self):
        import torch
        from torch.nn.attention import sdpa_kernel, SDPBackend
        from .separators.attention_policy import TiledAttention
        torch.manual_seed(123)
        call = torch.nn.functional.scaled_dot_product_attention
        for dtype in (torch.float16, torch.bfloat16):
            for length in (62, 348, 1101, 2088, 2232):
                parts = torch.randn(2, length, 3, 4, 64, dtype=dtype, device='cuda')
                q, k, v = parts.permute(2, 0, 3, 1, 4)
                q, k = q.contiguous(), k.contiguous()
                with torch.inference_mode(), torch.autocast('cuda', dtype), sdpa_kernel(SDPBackend.MATH):
                    reference = call(q, k, v)
                    with TiledAttention() as policy:
                        actual = call(q, k, v)
                    self.assertEqual(policy.calls, 1)
                    self.assertEqual(actual.dtype, dtype)
                    torch.testing.assert_close(actual, reference, rtol=.01, atol=.008 if dtype == torch.bfloat16 else .001)

    @skipUnless(os.getenv('TILED_HIP_TESTS') == '1', 'requires ROCm with Triton')
    def test_adaptive_dispatch_falls_back_once(self):
        from unittest.mock import patch
        import torch
        from .separators.attention_policy import TiledAttention
        q = torch.randn(1, 2, 62, 64, device='cuda', dtype=torch.float16)
        call = torch.nn.functional.scaled_dot_product_attention
        with torch.inference_mode(), torch.autocast('cuda', torch.float16):
            expected = call(q, q, q)
            with patch('torch.backends.cuda.can_use_flash_attention', return_value=True) as probe:
                with TiledAttention(adaptive=True) as native:
                    for _ in range(2):
                        torch.testing.assert_close(call(q, q, q), expected)
                probe.assert_called_once()
                self.assertEqual(native.fallbacks, 2)
            with patch.object(TiledAttention, 'prefer_native', return_value=False), patch(
                    'api.separators.tiled_attention.dense_attention', side_effect=ValueError) as rejected:
                with TiledAttention(adaptive=True) as policy:
                    for _ in range(2):
                        torch.testing.assert_close(call(q, q, q), expected)
                rejected.assert_called_once()
                self.assertTrue(policy.disabled)
                self.assertEqual(policy.fallbacks, 2)

    def test_profile(self):
        import torch
        from .profiling import profile_window
        layer = torch.nn.Linear(8, 8).eval()
        original = torch.nn.functional.scaled_dot_product_attention
        stats = {}
        with torch.inference_mode(), profile_window(layer, False, stats):
            q = layer(torch.randn(1, 2, 4, 8))
            torch.nn.functional.scaled_dot_product_attention(q, q, q)
        self.assertAlmostEqual(sum(stats['exclusive_pct'].values()), 100)
        self.assertEqual(stats['qkv'][0]['layout'][0][0], (1, 2, 4, 8))
        self.assertIs(torch.nn.functional.scaled_dot_product_attention, original)
