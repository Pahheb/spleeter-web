"""Cache tests use tiny private arrays and no model downloads."""
import os
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from .native_cache import NativeCache, enabled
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
