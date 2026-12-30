from unittest.mock import patch

from django.test import SimpleTestCase

from .job_precision import advertised, job_policy
from .native_cache import enabled


class PrecisionPolicyTests(SimpleTestCase):
    @patch('api.job_precision.supports_fp16', return_value=True)
    def test_switch_precision_without_worker_restart(self, support):
        with patch.dict('os.environ', {'NATIVE_CACHE_DIR': 'private'}, clear=True):
            fast = job_policy('bs_roformer_6s', {}, 'auto', 'rocm')
            reference = job_policy('bs_roformer_6s', {}, 'fp32', 'rocm')
            again = job_policy('bs_roformer_6s', {}, 'fp16', 'rocm')
            self.assertEqual((fast.precision, fast.attention, fast.rotary), ('fp16', 'auto', 'complex'))
            self.assertEqual((reference.precision, reference.attention, reference.rotary), ('fp32', 'auto', 'complex'))
            self.assertEqual(fast, again)
            self.assertFalse(enabled(fast))
            self.assertTrue(enabled(reference))

    @patch('api.job_precision.supports_fp16', return_value=False)
    def test_unavailable_precision_is_resolved_to_fp32(self, support):
        with patch.dict('os.environ', {'DEFORMER_PRECISION': 'fp16'}, clear=True):
            for backend in ('cpu', 'rocm', 'cuda'):
                self.assertEqual(job_policy('deformer', {}, 'auto', backend).precision, 'fp32')
                self.assertEqual(job_policy('deformer', {}, 'fp16', backend).precision, 'fp32')
            self.assertIsNone(job_policy('htdemucs', {}, 'auto', 'rocm'))

    @patch('api.job_precision.supports_fp16', return_value=True)
    def test_reference_and_lowmem_override_automatic_mixed_precision(self, support):
        with patch.dict('os.environ', {'DEFORMER_PRECISION': 'fp16', 'DEFORMER_ATTENTION': 'tiled'}, clear=True):
            reference = job_policy('deformer', {}, 'fp32', 'rocm')
            low = job_policy('deformer', {'lowmem': True}, 'auto', 'rocm')
            self.assertEqual(reference, low)
            self.assertEqual((low.precision, low.attention, low.rotary), ('fp32', 'reference', 'complex'))

    def test_capability_is_based_on_worker_configuration(self):
        with patch.dict('os.environ', {'ROCM_ARCH': 'gfx1103', 'SEPARATION_DEVICE': 'auto',
                                       'DEFORMER_DEVICE': 'cpu', 'BS_ROFORMER_PRECISION': 'fp32'}, clear=True):
            self.assertEqual(advertised(True), {
                'deformer': {'fp16': False, 'default': 'fp32'},
                'bs_roformer': {'fp16': True, 'default': 'fp32'},
            })
