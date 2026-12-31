"""Cache tests use tiny private arrays and no model downloads."""
import os
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

import numpy as np

from .native_cache import (NativeCache, TIMING_ONLY_ADAPTER_DIGESTS, cached,
                           canonical_file_digest, digest, enabled, identity)
from .performance import Inference


class CacheTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.names = ('a', 'b')
        self.outputs = {name: np.arange(60, dtype=np.float32).reshape(30, 2).T + i
                        for i, name in enumerate(self.names)}
        self.compute = Mock(return_value=self.outputs)
        self.cache = NativeCache(tmp.name, 480 * 2)

    def get(self, key='a'):
        return self.cache.get(key * 64, self.names, 30, self.compute)

    def test_exact_and_eviction(self):
        self.get()
        self.get('b')
        data = self.get()
        self.assertEqual(self.compute.call_count, 2)
        for key in self.names:
            np.testing.assert_array_equal(self.outputs[key], data[key])
        data['a'][0, 0] = 123
        self.assertEqual(self.get()['a'][0, 0], 0)
        self.get('c')
        self.assertEqual(len(self.cache._entries()), 2)
        self.get('b')
        self.assertEqual(self.compute.call_count, 4)
        self.assertEqual(data['a'][0, 0], 123)

    @skipUnless(os.getenv('SEPARATION_AUDIO_TESTS') == '1', 'requires worker libraries')
    def test_quality_settings_never_alias_old_cache(self):
        from .stems import NATIVE
        path = self.cache.root / 'input'
        path.write_bytes(b'input')
        defaults = dict(algorithm=1, length=176400, rate=44100, overlap=.3,
                        native=list(NATIVE), blend='hann-periodic-0.01')

        def keys(**changes):
            return identity(path, self.outputs['a'], 'cpu', 'deformer',
                            dict(policy=vars(Inference()), overlap=.3), [path],
                            geometry=dict(defaults, **changes))

        current, previous = keys()
        self.assertTrue(previous)
        self.cache.get(previous, self.names, 30, self.compute)
        self.cache.get(current, self.names, 30, self.compute, legacy=previous)
        self.compute.assert_called_once()
        for modified, alias in [keys(overlap=.2), keys(length=9), keys(passes=2), keys(blend='linear')]:
            self.assertNotEqual(current, modified)
            self.assertIsNone(alias)

    def test_corruption_and_size_limit(self):
        self.get()
        [path] = self.cache._entries()
        path.write_bytes(bytes(480))
        with self.assertLogs('api.native_cache', level='WARNING'):
            self.get()
        self.assertEqual(self.compute.call_count, 2)
        self.cache.limit = 200
        self.get('c')
        self.get('c')
        self.assertEqual(self.compute.call_count, 4)

    def test_exact_timing_only_adapter_revisions_normalize_to_base(self):
        from pathlib import Path
        root = Path(__file__).parent / 'separators'
        expected = {
            'deformer_separator.py':
                'db7255a138469bd44a3579324e59f10908b47ed48f8771ca9733e3adbd1c83ea',
            'bs_roformer_separator.py':
                '8955ff96c58b22b4b69c92aad07f27a2c2e0bb261ff972b44381b51439d6aec4',
            'demucs_schedule.py':
                'da8445fad5f8491ca303e29e62ee38af5985c92e29a3263315298f38a16305e1',
            'demucs_separator.py':
                '77f5345e18b34dc2740e28f7ad061946209fb936f255f837444b102c2cf77651',
            'stem_fission_separator.py':
                '1948a5b262ef5a328cefd8eed0af54a61a1408322ff20ea4efc43c350354d7e2',
        }
        self.assertEqual(len(TIMING_ONLY_ADAPTER_DIGESTS), len(expected))
        for name, base_digest in expected.items():
            self.assertEqual(canonical_file_digest(root / name), base_digest)
        other = self.cache.root / 'weights'
        other.write_bytes(b'unrelated')
        # A different file's content is never rewritten to an adapter revision.
        self.assertEqual(canonical_file_digest(other), __import__('hashlib').sha256(b'unrelated').hexdigest())

    @skipUnless(os.getenv('SEPARATION_AUDIO_TESTS') == '1', 'requires worker libraries')
    def test_cc05_adapter_identity_is_a_native_cache_legacy_key(self):
        from pathlib import Path
        source = self.cache.root / 'input'
        source.write_bytes(b'input')
        adapter = self.cache.root / 'adapter'
        adapter.write_bytes(b'cc05-adapter')
        samples = self.outputs['a']
        options = dict(policy=vars(Inference()), overlap=.5)

        from . import native_cache
        cc05 = 'b13a346e789f4a6e9419b4989c2ad9f47b5664c2f80c533a1b17e21fc2eb3c0a'
        eda = 'db7255a138469bd44a3579324e59f10908b47ed48f8771ca9733e3adbd1c83ea'
        with patch('api.native_cache.digest',
                   autospec=True,
                   side_effect=lambda path: (
                       cc05 if Path(path) == adapter else
                       __import__('hashlib').sha256(Path(path).read_bytes()).hexdigest())):
            cc05_key, legacy = identity(source, samples, 'cpu', 'deformer', options, [adapter])
        raw_legacy = legacy if isinstance(legacy, (list, tuple)) else [legacy]
        self.assertGreater(len(raw_legacy), 0)
        self.assertNotEqual(cc05_key, raw_legacy[0])
        self.assertEqual(native_cache.canonical_identity({'files': [cc05]}),
                         {'files': [eda]})

    @skipUnless(os.getenv('SEPARATION_AUDIO_TESTS') == '1', 'requires worker libraries')
    def test_timing_only_adapter_upgrade_preserves_native_cache_key(self):
        from pathlib import Path
        source = self.cache.root / 'input'
        source.write_bytes(b'input')
        weights = self.cache.root / 'weights'
        weights.write_bytes(b'weights')
        adapter = Path(__file__).parent / 'separators' / 'deformer_separator.py'
        samples = self.outputs['a']
        options = dict(policy=vars(Inference()), overlap=.5)
        base_hash = TIMING_ONLY_ADAPTER_DIGESTS[digest(adapter)]
        with patch('api.native_cache.digest', autospec=True, side_effect=lambda path: (
                base_hash if Path(path) == adapter else __import__('hashlib').sha256(Path(path).read_bytes()).hexdigest())):
            base_key = identity(source, samples, 'cpu', 'deformer', options, [adapter, weights])
        current_key = identity(source, samples, 'cpu', 'deformer', options, [adapter, weights])
        self.assertEqual(current_key, base_key)
        # The base-generated cache entry is hit by the upgraded worker.
        self.cache._write(base_key, self.names, 30, 480, self.outputs)
        with patch.dict(os.environ, {'NATIVE_CACHE_DIR': str(self.cache.root.parent)}):
            result = cached(current_key, self.names, 30, self.compute)
        self.compute.assert_not_called()
        np.testing.assert_array_equal(result['a'], self.outputs['a'])
        # Changed weights still change the key.
        weights.write_bytes(b'changed weights')
        self.assertNotEqual(identity(source, samples, 'cpu', 'deformer', options, [adapter, weights]), current_key)

    @skipUnless(os.getenv('SEPARATION_AUDIO_TESTS') == '1', 'requires worker libraries')
    def test_identity(self):
        source = self.cache.root / 'input'
        source.write_bytes(b'input')
        weights = self.cache.root / 'weights'
        weights.write_bytes(b'weights')
        samples = self.outputs['a']
        options = dict(policy=vars(Inference()), overlap=.5)

        def key():
            return identity(source, samples, 'cpu', 'deformer', options, [weights])

        versions = [key()]
        samples[0, 0] += 1
        versions.append(key())
        options['overlap'] = .25
        versions.append(key())
        weights.write_bytes(b'new weights')
        versions.append(key())
        source.write_bytes(b'another recording')
        versions.append(key())
        self.assertEqual(len(set(versions)), len(versions))
        self.assertEqual(versions[-1], key())

    @skipUnless(os.getenv('SEPARATION_AUDIO_TESTS') == '1', 'requires worker libraries')
    def test_model_and_worker_policy_isolation(self):
        source = self.cache.root / 'input'
        source.write_bytes(b'input')
        weight = self.cache.root / 'checkpoint'
        weight.write_bytes(b'weights')
        samples = self.outputs['a']
        cases = [
            ('deformer', 's', .5, Inference()),
            ('deformer', 'm', .5, Inference()),
            ('deformer', 's', .25, Inference()),
            ('deformer', 's', .5, Inference(rotary='complex')),
            ('deformer', 's', .5, Inference(attention='math')),
            ('bs_roformer', 's', .5, Inference()),
        ]
        keys = [
            identity(source, samples, 'cpu', family, dict(
                checkpoint=checkpoint, overlap=overlap, policy=vars(policy)), [weight])
            for family, checkpoint, overlap, policy in cases
        ]
        self.assertEqual(len(set(keys)), len(cases))
        with patch.dict(os.environ, {'NATIVE_CACHE_DIR': str(self.cache.root)}):
            self.assertTrue(enabled(Inference()))
            self.assertFalse(enabled(Inference('fp16')))
            self.assertFalse(enabled(Inference('bf16')))

    def test_cache_error_does_not_retry_inference(self):
        with patch.dict(os.environ, {'NATIVE_CACHE_DIR': str(self.cache.root)}):
            with patch.object(NativeCache, '_read', side_effect=PermissionError()):
                with self.assertLogs('api.native_cache', level='WARNING'):
                    cached('a' * 64, self.names, 30, self.compute)
            self.compute.assert_called_once()
            self.compute.reset_mock()
            self.compute.side_effect = OSError('decoder')
            with self.assertRaisesRegex(OSError, 'decoder'):
                cached('a' * 64, self.names, 30, self.compute)
            self.compute.assert_called_once()

    def test_concurrent_miss(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(4) as executor:
            outputs = list(executor.map(self.get, ['a'] * 4))
        self.compute.assert_called_once_with()
        for result in outputs:
            np.testing.assert_array_equal(result['a'], self.outputs['a'])

    def test_exception_cleanup_and_scope(self):
        unrelated = self.cache.root / 'user.f32'
        unrelated.write_bytes(b'preserve')
        self.outputs['a'][0, 0] = np.inf
        with self.assertRaises(ValueError):
            self.get()
        self.assertFalse(list(self.cache.root.glob('*.part')))
        self.assertEqual(unrelated.read_bytes(), b'preserve')
        with patch.dict(os.environ, {'NATIVE_CACHE_DIR': str(self.cache.root)}, clear=True):
            self.assertTrue(enabled(Inference()))
            self.assertFalse(enabled(Inference('bf16')))
