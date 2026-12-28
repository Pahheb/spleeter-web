import subprocess
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from .inference import run_separation


class RunnerTests(TestCase):
    def setUp(self):
        self.mix = SimpleNamespace(separator='htdemucs', separator_args={'random_shifts': 0}, bitrate=0)

    @patch('api.inference.subprocess.Popen')
    def test_child_failure(self, spawn):
        spawn.return_value.wait.return_value = -9
        with self.assertRaisesRegex(RuntimeError, 'status -9'):
            run_separation(self.mix, 'in', 'out')
        self.assertTrue(spawn.call_args.kwargs['start_new_session'])

    @patch('api.inference.stop_process')
    @patch('api.inference.subprocess.Popen')
    def test_interruption(self, spawn, stop):
        spawn.return_value.wait.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            run_separation(self.mix, 'in', 'out')
        stop.assert_called_once_with(spawn.return_value)

    @patch('api.inference.stop_process')
    @patch('api.inference.subprocess.Popen')
    def test_missed_revoke(self, spawn, stop):
        class Mix(SimpleNamespace):
            objects = Mock()
            DoesNotExist = LookupError

        mix = Mix(**vars(self.mix), pk='job')
        Mix.objects.filter.return_value.exists.side_effect = [True, False]
        spawn.return_value.wait.side_effect = subprocess.TimeoutExpired('inference', 2)
        with self.assertRaisesRegex(LookupError, 'cancelled'):
            run_separation(mix, 'in', 'out')
        stop.assert_called_once_with(spawn.return_value)
