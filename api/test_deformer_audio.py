"""Opt-in local checks with the external inference package, no checkpoints."""
import os
import subprocess
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from . import stems
from .separators.deformer_separator import DeformerSeparator


@skipUnless(os.getenv('DEFORMER_AUDIO_TESTS') == '1', 'requires optional DeFormer inference package')
class AudioTests(TestCase):
    def test_sliced_inference(self):
        import torch
        from deformer import Separator
        from deformer.model import DeFormer, DeFormerConfig
        from deformer.low_memory import low_memory
        torch.manual_seed(0)
        cfg = DeFormerConfig(segment_samples=44100, dims=[4, 16, 32], slot_width=32, n_demix_layers=1)
        model = DeFormer(cfg).eval()
        separator = Separator(model, batch_size=1, overlap=0.5)
        for rate, signal in [(48000, torch.zeros(1, 12000)), (44100, torch.randn(2, 55000))]:
            with torch.inference_mode():
                expected = separator.separate(signal, rate)
                with low_memory(model, max_elements=20000):
                    actual = separator.separate(signal, rate)
            for key in stems.NATIVE:
                self.assertEqual(actual[key].shape, (2, signal.size(-1)))
                torch.testing.assert_close(actual[key], expected[key], rtol=2e-5, atol=2e-6)

    @skipUnless(os.getenv('DEFORMER_ZFTURBO') == '1', 'requires ZFTurbo adapter')
    def test_slot_decoding(self):
        import torch
        from deformer import Separator
        from deformer.model import DeFormer, DeFormerConfig
        from .separators.deformer_separator import lowmem_model
        torch.manual_seed(0)
        cfg = DeFormerConfig(segment_samples=44100, dims=[4, 16, 32], slot_width=32, n_demix_layers=1)
        original = DeFormer(cfg).eval()
        variant = lowmem_model(original, 'cpu')
        signal = torch.randn(2, 55000)
        with torch.inference_mode():
            reference = Separator(original, batch_size=1, overlap=0.5).separate(signal, 44100)
            adapter = DeformerSeparator(dict(lowmem=True, overlap=0.5), 'cpu', 0)
            output = adapter.infer(Separator(variant, batch_size=1, overlap=0.5), signal, 44100)
        for key in stems.NATIVE:
            torch.testing.assert_close(output[key], reference[key], rtol=2e-5, atol=2e-6)

    def test_partial_decoder(self):
        import torch
        from deformer import Separator
        from deformer.model import DeFormer, DeFormerConfig
        from .separators.deformer_separator import lowmem_model
        torch.manual_seed(7)
        cfg = DeFormerConfig(segment_samples=44100, dims=[4, 16, 32], slot_width=32, n_demix_layers=1)
        signal = torch.randn(2, 55000)
        net = DeFormer(cfg).eval()
        names = ('vocals', 'e_guitar', 'drums')
        for lowmem in (False, True) if os.getenv('DEFORMER_ZFTURBO') == '1' else (False,):
            model = lowmem_model(net, 'cpu') if lowmem else net
            adapter = DeformerSeparator(dict(lowmem=lowmem, overlap=0.5), 'cpu', 0)
            adapter.slice_elements = 20000
            engine = Separator(model, batch_size=2, overlap=0.5)
            from .profiling import profile_window
            stats = {}
            with profile_window(model, False, stats):
                subset = adapter.infer(engine, signal, 44100, names)
            self.assertIn('JointFusionLayer', stats['inclusive_ms'])
            self.assertEqual(tuple(subset), names)
            self.assertEqual(model.bottleneck.n_slots, 12)
            self.assertEqual(model.n_slots, 12)
            reference = adapter.infer(engine, signal, 44100)
            self.assertEqual(len(reference), 12)
            from .separators.rotary import configure_deformer
            configure_deformer(model)
            adapter.rows, adapter.mlp_tokens = 3, 4096
            if lowmem:
                model.slots_per_decode = 2
                model.attention_chunk_rows = 3
            chunked = adapter.infer(engine, signal, 44100, names)
            for name in names:
                torch.testing.assert_close(chunked[name], reference[name], rtol=2e-5, atol=2e-6)
                torch.testing.assert_close(subset[name], reference[name], rtol=2e-5, atol=2e-6)

    def test_cache_across_modes_and_formats(self):
        import soundfile
        import torch
        signal = torch.arange(64, dtype=torch.float32).reshape(2, 32) / 1000
        values = {key: signal for key in stems.NATIVE}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'NATIVE_CACHE_DIR': tmp}):
            root = Path(tmp)
            source = root / 'source.wav'
            soundfile.write(source, signal.T.numpy(), 44100)
            opts = dict(checkpoint='s', mode=12, overlap=0.5)
            first = DeformerSeparator(opts, 'cpu', 0)
            second = DeformerSeparator(dict(opts, mode=6), 'cpu', 1)
            with patch('api.separators.deformer_separator.checkpoint', return_value=source), \
                    patch.object(DeformerSeparator, 'load') as load, \
                    patch.object(DeformerSeparator, 'infer', return_value=values):
                first.separate_into_parts(source, root)
                parts = {k: k == 'guitar' for k in stems.groups(6)}
                second.create_static_mix(parts, source, root / 'guitar.flac')
                load.assert_called_once()
                audio, _ = soundfile.read(root / 'guitar.flac', dtype='float32')
                torch.testing.assert_close(torch.from_numpy(audio.T), signal * 2, atol=2e-7, rtol=0)
                second.args['overlap'] = .25
                second.create_static_mix(parts, source, root / 'second.flac')
                self.assertEqual(load.call_count, 2)

    def test_codec_and_mix(self):
        import soundfile
        import torch
        # Distinct signed values expose channel swaps and independent gain changes.
        sources = {key: torch.tensor([[0.004], [-0.002]]).repeat(1, 4800) * (i + 1)
                   for i, key in enumerate(stems.NATIVE)}
        for mode, bitrate, ext in [(4, 0, 'wav'), (6, 1, 'flac'), (12, 256, 'mp3')]:
            separator = DeformerSeparator(dict(checkpoint='s', mode=mode, overlap=0.5), 'cpu', bitrate)
            with tempfile.TemporaryDirectory() as tmp, patch.object(separator, 'load'), \
                    patch.object(separator, 'infer', return_value=sources):
                target = Path(tmp)
                source = target / 'source.wav'
                soundfile.write(source, [0.0] * 4800, 48000)
                separator.separate_into_parts(source, target)
                groups = stems.groups(mode)
                selected = {name: name in ('vocals', 'drums', 'guitar', 'sfx') for name in groups}
                separator.create_static_mix(selected, source, target / ('mix.' + ext))
                groups['mix'] = [key for name in groups if selected[name] for key in groups[name]]
                for key, names in groups.items():
                    path = target / (key + '.' + ext)
                    raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'f32le', '-'])
                    actual = torch.frombuffer(bytearray(raw), dtype=torch.float32).reshape(-1, 2).T
                    self.assertEqual(actual.shape, (2, 4800))
                    self.assertTrue(torch.isfinite(actual).all())
                    if ext != 'mp3':
                        torch.testing.assert_close(actual, sum(sources[name] for name in names),
                                                   atol=2e-7, rtol=0)
