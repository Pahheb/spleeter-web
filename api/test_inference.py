import subprocess
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from .inference import run_separation


class RunnerTests(TestCase):
    def setUp(self):
        self.mix = SimpleNamespace(separator='htdemucs', separator_args={'random_shifts': 0}, bitrate=0)

    @patch('api.tasks.get_separator')
    @patch('api.devices.resolve', return_value='cpu')
    def test_log_worker_precision(self, resolve, separator):
        from .inference import separate
        from .performance import Inference
        separator.return_value.performance = Inference('bf16', 'auto', 'complex')
        with patch.dict('os.environ'), self.assertLogs(level='WARNING') as logs:
            separate(dict(separator='deformer', args={}, bitrate=0, parts=None,
                          source='input', destination='output'))
        self.assertIn('backend=cpu precision=BF16 attention=auto rotary=complex', ' '.join(logs.output))
        separator.return_value.separate_into_parts.assert_called_once_with('input', 'output')

    @patch('api.tuning.replay_tuning')
    @patch('api.tasks.get_separator')
    @patch('api.devices.resolve', return_value='cpu')
    def test_no_tuning_for_cpu(self, resolve, separator, replay):
        from .inference import separate
        from .performance import Inference
        separator.return_value.performance = Inference()
        with patch.dict('os.environ', {'ROCM_TUNING_FILE': 'local.csv'}):
            separate(dict(separator='bs_roformer_6s', args={}, bitrate=0, parts=None,
                          source='input', destination='output'))
        replay.assert_not_called()

    @patch('api.inference.subprocess.Popen')
    def test_report_precision_before_inference_finishes(self, spawn):
        from pathlib import Path
        from .models import TaskStatus

        class Mix(SimpleNamespace):
            objects = Mock()

        mix = Mix(**vars(self.mix), pk='job', inference_precision='fp32')
        rows = Mix.objects.filter.return_value

        def wait(timeout):
            result = Path(spawn.call_args.args[0][-1]).with_suffix('.precision')
            if not result.exists():
                result.write_text('fp32')
                raise subprocess.TimeoutExpired('inference', timeout)
            rows.update.assert_called_once_with(effective_precision='fp32')
            return 0

        spawn.return_value.wait.side_effect = wait
        run_separation(mix, 'in', 'out')
        Mix.objects.filter.assert_called_with(pk='job', status=TaskStatus.IN_PROGRESS)
        rows.update.assert_called_once_with(effective_precision='fp32')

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
