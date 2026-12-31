"""Resumable Demucs v4. Scheduling adapted from Meta Demucs 4.0.1 apply.py (MIT)."""
import hashlib
from pathlib import Path
import random

import demucs.apply
from demucs.apply import apply_model, BagOfModels, TensorChunk
import torch

from api import native_cache, timing
from api.performance import Inference


def members(model):
    if isinstance(model, BagOfModels):
        return list(zip(model.models, model.weights))
    return [(model, [1.] * len(model.sources))]


def position_range(net):
    # Demucs 4.0.1 consumes a random draw even for a fixed sinusoidal shift of zero.
    transformer = getattr(net, 'crosstransformer', None)
    if getattr(transformer, 'emb', None) == 'sin':
        return transformer.sin_random_shift + 1
    return 0


def schedule(model, samples, quality, segment):
    rng = random.Random(quality['seed'] or 0)
    starts, ends, streams = [], [], []
    origin = 0
    for member, (net, weights) in enumerate(members(model)):
        length = int(net.samplerate * (segment if segment is not None else net.segment))
        stride = int((1 - quality['overlap']) * length)
        if not 0 < stride <= length:
            raise ValueError('Invalid Demucs stride')
        for shift in range(max(1, quality['shifts'])):
            maximum = int(.5 * net.samplerate) if quality['shifts'] else 0
            offset = rng.randint(0, maximum) if quality['shifts'] else None
            trim = maximum - (offset or 0)
            frames = samples + trim
            streams.append(dict(member=member, weights=list(weights), shift=shift, offset=offset,
                                origin=origin, frames=frames, trim=trim, length=length, stride=stride,
                                first=len(starts)))
            positions = streams[-1]['positions'] = []
            for start in range(0, frames, stride):
                if position_range(net):
                    positions.append(rng.randrange(position_range(net)))
                starts.append(origin + start)
                ends.append(origin + min(frames, start + length))
            origin += frames
    return dict(algorithm=2, starts=starts, ends=ends, streams=streams, frames=origin, batch=1,
                channels=model.audio_channels, rate=model.samplerate, names=list(model.sources),
                input_frames=samples, quality=quality)


def render(model, mix, plan, device, segment, session):
    """Match upstream normalization, shifted TensorChunk context and bag addition order."""
    if session:
        session.initialize(**plan)
    rng = random.Random(plan['quality']['seed'] or 0)
    total = 0.
    totals = [0.] * len(model.sources)
    for member, (net, weights) in enumerate(members(model)):
        shifted_sum = 0.
        streams = [s for s in plan['streams'] if s['member'] == member]
        for stream in streams:
            origin, frames = stream['origin'], stream['frames']
            length, stride = stream['length'], stream['stride']
            signal = mix
            if stream['offset'] is not None:
                maximum = int(.5 * net.samplerate)
                if rng.randint(0, maximum) != stream['offset']:
                    raise ValueError('Demucs offset schedule mismatch')
                padded = TensorChunk(mix).padded(mix.shape[-1] + 2 * maximum)
                signal = TensorChunk(padded, stream['offset'], frames)
            result = torch.zeros(len(model.sources), net.audio_channels, frames)
            counter = torch.zeros(frames)
            done = session.restore(result, counter, origin) if session else 0
            triangle = torch.cat([torch.arange(1, length // 2 + 1, device=device),
                                  torch.arange(length - length // 2, 0, -1, device=device)])
            weight = triangle / triangle.max()
            for index, start in enumerate(range(0, frames, stride), stream['first']):
                if position_range(net):
                    state = rng.getstate()
                    if rng.randrange(position_range(net)) != stream['positions'][index - stream['first']]:
                        raise ValueError('Demucs position schedule mismatch')
                if index < done:
                    continue
                if session:
                    session.boundary()
                chunk = TensorChunk(signal, start, length)
                if position_range(net):
                    previous = random.getstate()
                    random.setstate(state)
                try:
                    value = apply_model(net, chunk, device=device, split=False, shifts=0, segment=segment)[0]
                finally:
                    if position_range(net):
                        random.setstate(previous)
                size = value.shape[-1]
                result[..., start:start + size] += (weight[:size] * value).cpu()
                counter[start:start + size] += weight[:size].cpu()
                if session:
                    session.state = dict(member=member, shift=stream['shift'], segment=start)
                    session.commit(result, counter, index + 1, origin)
            if not (counter > 0).all():
                raise RuntimeError('Uncovered Demucs samples')
            result /= counter
            shifted_sum += result[..., stream['trim']:]
        net.cpu()
        shifted_sum /= len(streams)
        for k, weight in enumerate(weights):
            shifted_sum[k] *= weight
            totals[k] += weight
        total += shifted_sum
    for k, weight in enumerate(totals):
        total[k] /= weight
    return total


@torch.inference_mode()
def separate(adapter, model, source, wave):
    session = adapter.session
    plan = schedule(model, wave.shape[-1], adapter.quality, adapter.segment)
    policy = Inference()
    names = plan['names']
    frames = wave.shape[-1]
    # Hash loaded tensors, including buffers. A bag name alone is not a weight identity.
    digest = hashlib.sha256()
    for name, value in model.state_dict().items():
        digest.update(str((name, value.dtype, tuple(value.shape))).encode())
        digest.update(value.detach().cpu().contiguous().numpy().tobytes())
    package = Path(demucs.apply.__file__).parent
    files = [__file__, Path(__file__).with_name('demucs_separator.py'), *sorted(package.glob('*.py'))]
    key = native_cache.identity(source, wave, adapter.device, adapter.model_name,
                                dict(policy=vars(policy), weights=digest.hexdigest()), files,
                                geometry=plan, evidence=session.identity if session else None)
    if session:
        session.verify()

    def compute():
        timing.stage(timing.attempt_of(adapter), 'inferring')
        ref = wave.mean(0)
        std = ref.std(unbiased=ref.numel() > 1)
        if std.item() == 0:
            std = torch.ones_like(std)
        mean = ref.mean()
        result = render(model, ((wave - mean) / std)[None], plan, adapter.device, adapter.segment, session)
        result *= std
        result += mean
        if not torch.isfinite(result).all():
            raise RuntimeError('Demucs returned non-finite samples')
        return {name: data.numpy() for name, data in zip(names, result)}

    if native_cache.enabled(policy):
        computed = False

        def run():
            nonlocal computed
            computed = True
            return compute()

        values = native_cache.cached(key, names, frames, run)
        if not computed:
            timing.cache(timing.attempt_of(adapter), 1, 0)
    else:
        values = compute()
    if session:
        session.boundary()
    return torch.stack([torch.from_numpy(values[name]) for name in names])
