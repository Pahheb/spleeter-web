"""Small offline regression tests for resumable quality comparisons and sensor gates."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from . import quality_campaign as campaign, quality_guard as guard


class RunnerTests(unittest.TestCase):
    def test_budget_and_temperature(self):
        row = dict(edge=54, tctl=60, available_mib=8192)
        self.assertTrue(guard.safe(row))
        for override in (dict(edge=78), dict(tctl=90), dict(available_mib=4095)):
            self.assertFalse(guard.safe({**row, **override}))
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / 'trial'
            folder.mkdir()
            (folder / 'sample.sensors').write_text('{"active_s": 1}\n{"active_s": 12}\n')
            self.assertEqual(guard.remaining_seconds(Path(root)), 12 * 3600 - 12)

    def test_private_artifact_reuse(self):
        signal = np.random.default_rng(42).standard_normal((2, 3000)).astype('float32')

        def infer(cmd, stdout, **kwargs):
            path = Path(cmd[cmd.index('--save-output') + 1])
            with path.open('xb') as stream:
                np.save(stream, np.stack([signal * .999]))
            print(json.dumps(dict(options={'names': ['vocals']}, boundaries=[1500], median_s=2.)), file=stdout)

        with tempfile.TemporaryDirectory() as root, patch.object(campaign, 'read', return_value=signal), \
                patch('subprocess.run', side_effect=infer) as worker:
            folder = Path(root)
            (folder / 'clip').write_bytes(b'local input')
            weights = folder / 'weights'
            weights.write_bytes(b'first')
            case = dict(model='htdemucs', track='track', split='screen', mix='clip', flags=[],
                        weights=[str(weights)], runtime='test', truth={'vocals': 'clip'},
                        groups={'vocals': ['vocals']}, score_frames=[500, 2500])
            setting = dict(name='default', flags=[])
            first = campaign.execute(case, setting, folder, folder)
            second = campaign.execute(case, setting, folder, folder)
            self.assertEqual(first['id'], second['id'])
            self.assertAlmostEqual(first['stems']['vocals']['sdr_db'], 60, places=2)
            self.assertEqual(worker.call_count, 1)
            weights.write_bytes(b'second')
            self.assertNotEqual(campaign.execute(case, setting, folder, folder)['id'], first['id'])
            self.assertEqual(worker.call_count, 2)
