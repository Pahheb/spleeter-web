"""Queue adapter for Meta Stem Fission. See the upstream MIT notices in docs."""
import logging
from pathlib import Path
import subprocess

from api import fission as sf, timing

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


def encode(target, results, rate, bitrate, boundary, attempt=None):
    from api.util import output_format_to_ext
    import torch

    timing.stage(attempt, 'encoding')
    ext = output_format_to_ext(bitrate)
    peak = 0.
    for value in results.values():
        if not torch.isfinite(value).all():
            raise ValueError('Non-finite Stem Fission output')
        peak = max(peak, value.abs().max().item())
    scale = max(1., peak / .999999) if ext != 'wav' else 1.
    codec = {'wav': ['-c:a', 'pcm_f32le'], 'flac': ['-c:a', 'flac', '-sample_fmt', 's32'],
             'mp3': ['-b:a', f'{bitrate}k']}[ext]
    items = list(results.items())
    for position, (name, value) in enumerate(items):
        boundary()
        timing.stage_progress(attempt, position, len(items))
        path = Path(target, f'{name}.{ext}') if name else Path(target)
        data = value if scale == 1 else value / scale
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'f32le', '-ar', str(rate),
                        '-ac', '2', '-i', 'pipe:0', *codec, str(path)], input=data.T.numpy().tobytes(), check=True)
        timing.stage_progress(attempt, position + 1, len(items))


# Schedule and FP32 overlap-add adapted from Meta's stem_fission/pipeline.py (MIT).
# Keep upstream waveform resampling, short chunk handling, feature extraction,
# fades, order of additions and all neural network forwards untouched.
def refinement(network, mixture, features, passes, session, index, number, base=0.0, span=1.0):
    """Continue Meta's iterative separator (MIT) at a complete consistency update."""
    import hashlib
    import json
    import os
    import numpy as np
    import torch
    from api import render_queue as rq

    if passes > len(network.pass_embedding):
        raise rq.Incompatible('Unsupported refinement schedule')
    path = session.folder / f'pass-{index}-{number}.pending'
    tag = json.dumps([session.folder.name, path.name, session.identity, passes], sort_keys=True).encode()
    shape = (1, network.outputs, *mixture.shape[1:])
    first = 0
    mixture = mixture.unsqueeze(1)
    if path.exists():
        if path.is_symlink() or path.stat().st_size != 33 + 4 * int(np.prod(shape)):
            raise rq.Incompatible('Invalid refinement state')
        with path.open('rb') as stream:
            checksum, header = stream.read(32), stream.read(1)
            data = np.fromfile(stream, dtype='<f4')
        first = header[0]
        if (not 0 < first < passes or not np.isfinite(data).all() or
                hashlib.sha256(tag + header + data.tobytes()).digest() != checksum):
            raise rq.Incompatible('Damaged refinement state. Restart this job.')
        estimates = torch.from_numpy(data).view(shape).to(mixture.device)
    else:
        estimates = (mixture / network.outputs).expand(-1, network.outputs, -1, -1)

    residuals = [adapter(features[:, ::stride]) for adapter, stride in
                 zip(network.adapters, (1, *network.config.strides))]
    for step in range(first, passes):
        session.boundary()
        timing.partial(session.attempt, index, base + span * step / max(1, passes))
        estimates = network._estimate(estimates, residuals, network.pass_embedding[step])
        estimates = estimates + (mixture - estimates.sum(1, keepdim=True)) / network.outputs
        if step + 1 < passes:
            data = estimates.cpu().contiguous().numpy()
            if data.shape != shape or data.dtype != np.dtype('<f4') or not np.isfinite(data).all():
                raise ValueError('Invalid intermediate refinement estimate')
            payload = bytes([step + 1]) + data.tobytes()
            stage = path.with_suffix('.part')
            with stage.open('wb') as stream:
                stream.write(hashlib.sha256(tag + payload).digest())
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            stage.replace(path)
            rq.sync_directory(session.folder)
        timing.partial(session.attempt, index, base + span * (step + 1) / max(1, passes))
    return estimates[:, :network.config.stems]


def network_boundary(model, session, index, chunk):
    """Save complete Large networks within a long, still uncommitted window.

    A single temporary estimate per independent network, bound to this storage
    UUID and window. The committed window count always wins after a crash.
    """
    import os
    import hashlib
    import numpy as np
    import torch
    from api import render_queue as rq

    networks = model.separators
    version = session.job.specification.get('version') if hasattr(session, 'job') else 1
    iterative = version == 2 and model.passes > 1 and any(
        getattr(net, 'pass_embedding', None) is not None for net in networks.values())
    if (len(networks) == 1 and not iterative) or not hasattr(session, 'folder'):
        return model._separate_chunk(chunk)
    folder = session.folder

    def protected(network, number):
        def forward(mixture, features, passes):
            session.boundary()
            frames = mixture.size(-1)
            path = folder / f'network-{index}-{number}.pending'

            def checksum(data):
                # Bind the private payload to this window, network and storage generation.
                sha = hashlib.sha256(f'{folder.name}/{path.name}'.encode())
                sha.update(data)
                return sha.digest()

            if path.exists():
                if path.is_symlink() or path.stat().st_size != frames * 8 + 32:
                    raise rq.Incompatible('Invalid intermediate network result. Restart this render.')
                with path.open('rb') as stream:
                    expected = stream.read(32)
                    data = np.fromfile(stream, dtype='<f4')
                if checksum(data) != expected or not np.isfinite(data).all():
                    raise rq.Incompatible('Corrupt intermediate network result. Restart this render.')
                return torch.from_numpy(data).view(1, 1, 2, frames).to(mixture.device)
            base = number / max(1, len(networks))
            span = 1.0 / max(1, len(networks))
            timing.partial(session.attempt, index, base)
            if iterative:
                value = refinement(network, mixture, features, passes, session, index, number, base, span)
            else:
                value = network(mixture, features, passes)
            timing.partial(session.attempt, index, base + span)
            if number + 1 < len(networks):
                data = value.cpu().contiguous().numpy()
                if data.shape != (1, 1, 2, frames) or data.dtype != np.dtype('<f4') or not np.isfinite(data).all():
                    raise ValueError('Invalid instrument estimate')
                stage = path.with_suffix('.part')
                with stage.open('wb') as stream:
                    stream.write(checksum(data))
                    data.tofile(stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                stage.replace(path)
                rq.sync_directory(folder)
            return value
        return forward

    # Leave feature extraction, padding and the iterative networks in Meta's
    # official chunk routine. On resume only the encoder needs repeating.
    model.separators = {key: protected(network, i) for i, (key, network) in enumerate(networks.items())}
    try:
        return model._separate_chunk(chunk)
    finally:
        model.separators = networks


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
            timing.partial(session.attempt, index, 0.0)
            start = starts[index]
            end = min(start + config['length'], mixture.shape[-1])
            window = self._window(end - start, first=start == 0, last=end == mixture.shape[-1])
            chunk = mixture[:, start:end].to(self.device)
            estimates = window * network_boundary(self, session, index, chunk)
            total[..., start:end] += estimates.cpu()
            weight[start:end] += window.cpu()
            session.commit(total, weight, index + 1)
            if hasattr(session, 'folder'):
                for path in session.folder.glob('pass-*.pending'):
                    path.unlink(missing_ok=True)
                for path in session.folder.glob('network-*.pending'):
                    path.unlink(missing_ok=True)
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


def limit_rows(model, tokens=8192):
    """Bound intermediate feed-forward buffers without changing attention context."""
    import torch
    from stem_fission.separator import SpectralAttention, TransformerBlock

    def sliced(forward, axis):
        def run(x, *args):
            # SpectralAttention is frame independent. Axial blocks are batch independent.
            rows = max(1, tokens // (1025 if axis else x.size(1)))
            if x.size(axis) <= rows:
                return forward(x, *args)
            return torch.cat([forward(piece, *args) for piece in x.split(rows, dim=axis)], dim=axis)
        return run

    def convolution(forward):
        def run(x):
            # All separator Conv2d layers use stride one, kernel 3 and padding 1.
            # Include a one-frame halo so interior output never sees tile-edge padding.
            size = x.size(2)
            result = []
            for start in range(0, size, 32):
                left = max(0, start - 1)
                stop = min(size, start + 32)
                y = forward(x[:, :, left:stop + 1])
                result.append(y[:, :, start-left:stop-left])
            return torch.cat(result, dim=2)
        return run

    for network in model.separators.values():
        for layer in network.modules():
            if isinstance(layer, SpectralAttention):
                layer.forward = sliced(layer.forward, 1)
            elif isinstance(layer, TransformerBlock):
                layer.forward = sliced(layer.forward, 0)
            elif (isinstance(layer, torch.nn.Conv2d) and layer.kernel_size == (3, 3)
                  and layer.padding == layer.dilation == layer.stride == (1, 1)):
                layer.forward = convolution(layer.forward)


def paced():
    """Optional operator spacing on thermally constrained, shared-memory GPUs."""
    import time
    import torch

    class Pace(torch.overrides.TorchFunctionMode):
        def __torch_function__(self, func, types, args=(), kwargs=None):
            begin = time.monotonic()
            result = func(*args, **(kwargs or {}))
            torch.cuda.synchronize()
            elapsed = time.monotonic() - begin
            if elapsed > .002:
                time.sleep(min(.45, elapsed * 2))
            return result
    return Pace()


def load(config, missing, device, precision, boundary):
    import torch
    from stem_fission import StemSeparator, MODELS
    from .fission_weights import provision

    variant = config['model']
    spec = MODELS[variant]
    dtype = {'bf16': torch.bfloat16, 'fp32': torch.float32, 'fp16': torch.float16}[precision]
    weights = [spec.encoder_weights, *(path for group, path in spec.separator_weights.items()
                                       if set(group).intersection(missing))]
    if not set(weights).issubset(config['weights']):
        raise ValueError('Stem Fission release does not match the saved weight manifest')
    folder = None
    for name in weights:
        folder = provision(name, boundary).parent
    boundary()
    model = StemSeparator.from_pretrained(variant, stems=missing, device=device, dtype=dtype,
                                           quality=config['quality'], weights_dir=folder)
    if (model.overlap != config['factor'] or model.extend_edges != config['extend']
            or (variant == 'v1-Large' and model.passes != config['passes'])):
        raise ValueError('Incompatible upstream inference configuration')
    for network in [model.encoder, *model.separators.values()]:
        if any(p.dtype != dtype or p.device.type != device for p in network.parameters()):
            raise RuntimeError('Unexpected parameter device or precision')
    return model


def pin(session, hits, frames):
    """Snapshot reused native estimates before committing new windows.

    Cache and checkpoints can be on different volumes. Keep private verified
    copies only for partially cached renders, until normal job cleanup.
    """
    import os
    import numpy as np
    from api import native_cache, render_queue as rq

    session.folder.mkdir(parents=True, exist_ok=True)
    saved = session.job.execution.get('pins', {})
    pins = {}
    for name in saved or hits:
        if name not in sf.INSTRUMENTS:
            raise rq.Incompatible('Invalid pinned instrument')
        target = session.folder / f'{name}.cached'
        if saved:
            if (not target.is_file() or target.is_symlink() or target.stat().st_size != frames * 8
                    or native_cache.digest(target) != saved[name]):
                raise rq.Incompatible(f'Damaged cached dependency {name}. Restart this render.')
            hits[name] = np.memmap(target, mode='c', dtype='<f4', shape=(2, frames))
            pins[name] = saved[name]
        else:
            stage = target.with_suffix('.part')
            with stage.open('wb') as stream:
                hits[name].tofile(stream)
                stream.flush()
                os.fsync(stream.fileno())
            stage.replace(target)
            pins[name] = native_cache.digest(target)
    if pins:
        rq.sync_directory(session.folder)
    return pins


class FissionSeparator:
    session = None

    def __init__(self, model, args, device, bitrate, performance):
        self.model = model
        self.args = sf.options(model, args)
        self.device = device
        self.bitrate = bitrate
        self.performance = performance

    def boundary(self):
        if self.session:
            self.session.boundary()

    def create_static_mix(self, parts, input_path, output_path):
        selected = [key for key, keep in parts.items() if keep]
        values, rate = self.sources(input_path, selected)
        encode(output_path, {None: sum(values.values())}, rate, self.bitrate, self.boundary,
               timing.attempt_of(self))

    def separate_into_parts(self, input_path, output_path):
        from api.stems import available
        values, rate = self.sources(input_path, available(self.model, self.args))
        encode(output_path, values, rate, self.bitrate, self.boundary, timing.attempt_of(self))

    def sources(self, source, requested):
        import hashlib
        import os
        import torch
        import stem_fission
        from api import native_cache, render_queue as rq
        from api.performance import positive

        config = sf.plan(self.model, self.args, requested)
        session = self.session
        attempt = timing.attempt_of(self)
        if session and session.job.specification.get('fission') != config:
            raise rq.Incompatible('Stem Fission request changed. Restore the matching worker or restart.')
        timing.stage(attempt, 'preparing')
        wave, rate = decode(source)
        frames = wave.size(-1)
        hip = bool(self.device == 'cuda' and torch.version.hip)
        rows = 8192 if hip else 0
        package = Path(stem_fission.__file__).parent
        files = [__file__, sf.__file__, *sorted(package.glob('*.py'))]
        # Only the group-specific network hashes enter individual cache keys.
        geometry = {k: v for k, v in config.items() if k not in ('requested', 'required', 'weights', 'quality')}
        identity = {}
        key, _ = native_cache.identity(source, wave, self.device, self.model,
            dict(policy=vars(self.performance), rate=rate, rows=rows, sdpa_limit=2**24 if hip else 0),
            files, geometry=geometry, evidence=identity)
        if session:
            session.identity.update(identity, configuration=config)
            session.verify()
        cache = None
        if os.getenv('NATIVE_CACHE_DIR'):
            try:
                cache = native_cache.NativeCache(os.environ['NATIVE_CACHE_DIR'], positive('NATIVE_CACHE_MIB', 4096) * 2**20)
            except OSError:
                LOG.warning('Native cache unavailable', exc_info=True)
        required = config['required']
        groups = [tuple(required)] if self.model == sf.SMALL else [(name,) for name in required]
        keys = {}
        hits = {}
        for group in groups:
            hashes = [sha for name, sha in config['weights'].items()
                      if self.model != sf.LARGE or '-encoder-' in name or f'-{group[0]}-' in name]
            keys[group] = hashlib.sha256((key + ''.join(hashes)).encode()).hexdigest()
            if cache and not (session and session.job.execution):
                hits.update(native_cache.lookup(cache, keys[group], group, frames) or {})
        pins = {}
        if session and (session.job.execution or (hits and len(hits) < len(required))):
            pins = pin(session, hits, frames)
        missing = [k for k in required if k not in hits]
        values = {k: torch.from_numpy(v) for k, v in hits.items()}
        timing.cache(attempt, len(required), len(missing))
        if missing:
            from contextlib import nullcontext
            timing.stage(attempt, 'loading')
            model = load(config, missing, self.device, self.performance.precision, self.boundary)
            if session:
                checkpointed(model, dict(config, pins=pins), session)
            if rows:
                limit_rows(model, rows)
            timing.stage(attempt, 'inferring')
            cool = hip and os.getenv('STEM_FISSION_PACE') == '1'
            with paced() if cool else nullcontext():
                with bounded_attention(2**24) if hip else nullcontext():
                    outputs = model.separate(wave, rate)
            del model
            self.boundary()
            if set(outputs) != set(missing) or any(t.shape != (2, frames) or t.dtype != torch.float32
                                                   or not torch.isfinite(t).all() for t in outputs.values()):
                raise ValueError('Invalid native Stem Fission estimates')
            values.update(outputs)
            if cache:
                for group in groups:
                    if group[0] in outputs:
                        native_cache.publish(cache, keys[group], group, frames, outputs)
        mixture = wave.expand(2, -1)
        if self.model == sf.LARGE and 'other' in requested:
            values['other'] = mixture - sum(values[k] for k in sf.INSTRUMENTS)
        elif self.model == sf.DEREVERB:
            values['dry_vocals'] = values['vocals']
            values['reverb'] = mixture - values['vocals']
        self.boundary()
        return {key: values[key] for key in requested}, rate
