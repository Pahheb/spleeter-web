import subprocess
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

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
        spawn.return_value.wait.side_effect = subprocess.TimeoutExpired('inference', 5)
        with self.assertRaises(subprocess.TimeoutExpired):
            run_separation(self.mix, 'in', 'out')
        stop.assert_called_once_with(spawn.return_value)
