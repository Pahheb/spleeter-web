"""Measure private cold write and warm FP32 hits, without a media library."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import time

import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', choices=('bs_roformer_6s', 'deformer_s', 'deformer_m'))
    parser.add_argument('audio', type=Path)
    parser.add_argument('--device', choices=('cpu', 'rocm', 'cuda'), default='cpu')
    args = parser.parse_args()
    import django
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'django_react.settings')
    django.setup()
    from api.devices import resolve
    from api.tasks import get_separator
    from api import native_cache
    import torch

    device = resolve(args.device)
    model = args.model
    options = {}
    if model.startswith('deformer_'):
        options = dict(mode=12, overlap=.5, checkpoint=model.split('_')[1])
        model = 'deformer'

    def clock():
        if device != 'cpu':
            torch.cuda.synchronize()
        return time.perf_counter()

    with tempfile.TemporaryDirectory() as root:
        os.environ['NATIVE_CACHE_DIR'] = root
        reference = None
        for index in range(2):
            adapter = get_separator(model, options, 0, device == 'cpu')
            if not native_cache.enabled(adapter.performance):
                parser.error('Use FP32')
            if index:
                def unexpected_load():
                    raise RuntimeError('Cache miss during repeat')
                if model == 'deformer':
                    adapter.load = unexpected_load
                else:
                    adapter.get_model = unexpected_load
            output = Path(root) / str(index)
            output.mkdir()
            start = clock()
            adapter.separate_into_parts(args.audio, output)
            elapsed = clock() - start
            # Verify equality of raw FP32 arrays before file encoding as well.
            files = list(Path(root).glob('native-v1/*.f32'))
            if len(files) != 1:
                raise RuntimeError('Expected a single complete cache entry')
            digest = native_cache.digest(files[0])
            import soundfile
            waves = {p.stem: soundfile.read(p, dtype='float32')[0] for p in output.glob('*.wav')}
            if len(waves) != (12 if model == 'deformer' else 6):
                raise RuntimeError('Missing WAV files')
            if index:
                assert reference[0] == digest and waves.keys() == reference[1].keys()
                for key in waves:
                    np.testing.assert_array_equal(waves[key], reference[1][key])
            else:
                reference = digest, waves
            print(json.dumps(dict(cache='hit' if index else 'write', elapsed_s=elapsed,
                                  bytes=files[0].stat().st_size, stems=len(waves))), flush=True)


if __name__ == '__main__':
    main()
