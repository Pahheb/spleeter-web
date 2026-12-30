"""Queue adapter for Meta Stem Fission. See the upstream MIT notices in docs."""
import logging
from pathlib import Path
import subprocess

from api import fission as sf

LOG = logging.getLogger(__name__)


def decode(source):
    import json
    import numpy as np
    import torch

    info = subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries',
                                    'stream=sample_rate,channels', '-of', 'json', str(source)])
    stream = json.loads(info)['streams'][0]
    channels = min(2, stream['channels'])
    data = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(source), '-map',
                                    '0:a:0', '-ac', str(channels), '-f', 'f32le', '-'])
    array = np.frombuffer(data, dtype='<f4').reshape(-1, channels).T.copy()
    if not array.size or not np.isfinite(array).all():
        raise ValueError('Empty or non-finite input')
    return torch.from_numpy(array), int(stream['sample_rate'])


def encode(target, results, rate, bitrate, boundary):
    from api.util import output_format_to_ext
    import torch

    ext = output_format_to_ext(bitrate)
    peak = 0.
    for value in results.values():
        if not torch.isfinite(value).all():
            raise ValueError('Non-finite Stem Fission output')
        peak = max(peak, value.abs().max().item())
    scale = max(1., peak / .999999) if ext != 'wav' else 1.
    codec = {'wav': ['-c:a', 'pcm_f32le'], 'flac': ['-c:a', 'flac', '-sample_fmt', 's32'],
             'mp3': ['-b:a', f'{bitrate}k']}[ext]
    for name, value in results.items():
        boundary()
        path = Path(target, f'{name}.{ext}') if name else Path(target)
        data = value if scale == 1 else value / scale
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'f32le', '-ar', str(rate),
                        '-ac', '2', '-i', 'pipe:0', *codec, str(path)], input=data.T.numpy().tobytes(), check=True)


# Schedule and FP32 overlap-add adapted from Meta's stem_fission/pipeline.py (MIT).
# Keep upstream waveform resampling, short chunk handling, feature extraction,
# fades, order of additions and all neural network forwards untouched.
def checkpointed(model, config, session):
    import torch
    import torch.nn.functional as F
    from types import MethodType

    def separate_song(self, mixture):
        samples = mixture.shape[-1]
        padding, starts = sf.schedule(samples, config)
        mixture = F.pad(mixture, (padding, padding), mode='reflect')
        names = [name for group in self.separators for name in group]
        total = torch.zeros(len(names), *mixture.shape)
        weight = torch.zeros(mixture.shape[-1])
        done = session.begin(total, weight, names=names, starts=starts, padding=padding,
                             samples=samples, **config)
        for index in range(done, len(starts)):
            session.boundary()
            start = starts[index]
            end = min(start + config['length'], mixture.shape[-1])
            window = self._window(end - start, first=start == 0, last=end == mixture.shape[-1])
            estimates = window * self._separate_chunk(mixture[:, start:end].to(self.device))
            total[..., start:end] += estimates.cpu()
            weight[start:end] += window.cpu()
            session.commit(total, weight, index + 1)
        if not (weight > 0).all():
            raise ValueError('Incomplete overlap weights')
        return dict(zip(names, (total / weight)[..., padding:padding + samples]))

    model._separate_song = MethodType(separate_song, model)
    return model


def bounded_attention(limit):
    """Split only independent SDPA batches. Never partition the key or sequence axis."""
    import torch

    class Bounded(torch.overrides.TorchFunctionMode):
        def __torch_function__(self, func, types, args=(), kwargs=None):
            kwargs = kwargs or {}
            if func is torch.nn.functional.scaled_dot_product_attention and len(args) == 3:
                q, k, v = args
                mask = kwargs.get('attn_mask')
                if (q.ndim == 4 and k.size(0) == v.size(0) == q.size(0)
                        and (mask is None or mask.ndim <= 3) and not kwargs.get('dropout_p')):
                    rows = max(1, limit // (q.size(1) * q.size(2) * k.size(2)))
                    if rows < q.size(0):
                        return torch.cat([func(a, b, c, **kwargs)
                                          for a, b, c in zip(*(t.split(rows) for t in args))])
            return func(*args, **kwargs)
    return Bounded()
