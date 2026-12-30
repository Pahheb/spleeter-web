"""Cache tests use tiny private arrays and no model downloads."""
import os
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

import numpy as np

from .native_cache import NativeCache, cached, enabled, identity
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
