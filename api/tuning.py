"""Optional local TunableOp replay in isolated jobs."""
import logging

LOG = logging.getLogger(__name__)


def replay_tuning(path):
    """Read an offline table in an isolated inference process. Never tune jobs live."""
    from pathlib import Path
    import torch
    if not torch.version.hip or not Path(path).is_file():
        raise ValueError('Expected an existing ROCm TunableOp table')
    tuner = torch.cuda.tunable
    tuner.set_filename(str(path))
    tuner.tuning_enable(False)
    tuner.enable(True)
    if tuner.tuning_is_enabled() or not tuner.is_enabled():
        raise ValueError('Check conflicting PYTORCH_TUNABLEOP environment variables')
    results = tuner.get_results()
    if not results and tuner.read_file(str(path)):
        results = tuner.get_results()
    if not results:
        raise ValueError('Empty or incompatible TunableOp table. Retune on this worker.')
    LOG.warning('ROCm TunableOp replay enabled for %d recorded shapes', len(results))
    return len(results)
