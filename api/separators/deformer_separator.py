"""Optional adapter for Meta DeFormer, CC BY-NC 4.0. See docs/deformer.md."""
import hashlib
import logging
import os
import subprocess
import tempfile
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path

import requests

from api import native_cache, timing
from api.stems import NATIVE, groups
from api.performance import Inference, positive
from api.util import output_format_to_ext

LOG = logging.getLogger(__name__)
REVISION = '5e8783ca563f997dc697bc10c0241a1e42d63ee7'
# Official checksums.sha256 and file lengths at REVISION.
FILES = {
    's': (184163829, 'b29e871046261030f0d8a589d7d5f6db57b5779897cd9c0c4ede0c9f18dd2718'),
    'm': (610106807, '71e7349625f591af13ecfb2a6dee3411f80609be7066bb278826ef0952d6f7ae'),
    'paper': (623316505, '817259d48fdd71925e966dde29cfc5a0f018b7733fe054d60080de37d0ad8b81'),
    'paper_adv': (623319872, '5e7c18ff9bf9c1b5e515fb752f804f79cd1b717744fa0323ab06a58f7609ae98'),
}


def checkpoint(key, root=Path('pretrained_models/deformer')):
    from filelock import FileLock
    size, digest = FILES[key]
    folder = root / REVISION
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'deformer_{key}.pt'
    with FileLock(str(target) + '.lock', timeout=1800):
        # A terminated download may leave an unverified partial. The per-file
        # lock ensures no active writer owns these private staging files.
        for partial in folder.glob(f'.{target.name}.*.part'):
            partial.unlink(missing_ok=True)
        if target.exists():
            with target.open('rb') as handle:
                if target.stat().st_size == size and hashlib.file_digest(handle, 'sha256').hexdigest() == digest:
                    return target
            raise ValueError(f'Corrupt {target.name}. Move the invalid cache file aside before retrying.')
        if os.getenv('DEFORMER_OFFLINE') == '1':
            raise FileNotFoundError(f'{target.name} is missing from the offline cache.')
        url = f'https://huggingface.co/facebook/DeFormer/resolve/{REVISION}/{target.name}'
        for attempt in range(3):
            temp = None
            try:
                with requests.get(url, stream=True, timeout=(15, 120)) as response:
                    response.raise_for_status()
                    sha = hashlib.sha256()
                    with tempfile.NamedTemporaryFile(dir=folder, prefix=f'.{target.name}.',
                                                     suffix='.part', delete=False) as handle:
                        temp = Path(handle.name)
                        for data in response.iter_content(1024 * 1024):
                            handle.write(data)
                            sha.update(data)
                            if handle.tell() > size:
                                raise ValueError('Unexpected checkpoint length')
                    if temp.stat().st_size != size or sha.hexdigest() != digest:
                        raise ValueError(f'Integrity check failed for {target.name}')
                    temp.replace(target)
                    return target
            except requests.RequestException as error:
                if attempt == 2:
                    raise RuntimeError(f'Cannot download {target.name} from Hugging Face '
                                       f'({type(error).__name__}). Check network access.') from None
                time.sleep(2 ** attempt)
            finally:
                if temp:
                    temp.unlink(missing_ok=True)


def decode(path):
    from deformer import read_audio
    import soundfile
    try:
        wav, rate = read_audio(path)
        if wav.size(0) <= 2:
            return wav, rate
    except soundfile.LibsndfileError:
        pass
    with tempfile.TemporaryDirectory() as tmp:
        decoded = Path(tmp, 'decoded.wav')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-map', '0:a:0',
                        '-ac', '2', '-c:a', 'pcm_f32le', str(decoded)], check=True)
        return read_audio(decoded)


def combine(sources, names):
    # Avoid an additional full-song tensor for single-stem exports.
    if len(names) == 1:
        return sources[names[0]]
    out = sources[names[0]].clone()
    for name in names[1:]:
        out.add_(sources[name])
    return out


def lowmem_model(model, device):
    """Reuse the official weights and overlap-add, swapping only the forward pass."""
    try:
        from deformer_zfturbo.lowmem import DeFormerLowMem
    except ImportError as exc:
        raise RuntimeError('Rebuild the separation worker with DEFORMER_ZFTURBO=1.') from exc
    # Math SDPA on HIP materializes the attention matrix. Keep its row batch
    # small even when the checkpoint has many attention heads.
    variant = DeFormerLowMem(model.cfg, slots_per_decode=positive('DEFORMER_SLOTS_PER_DECODE', 1),
                             attention_chunk_rows=positive('DEFORMER_ATTENTION_ROWS', 4))
    variant.load_state_dict(model.state_dict(), strict=True, assign=True)
    return variant.to(device).eval()


@contextmanager
def selected_decoder(separator, names):
    """Narrow only independent readouts, retaining all joint attention slots."""
    if tuple(names) == NATIVE:
        yield
        return
    import torch
    from dataclasses import replace
    ids = [NATIVE.index(name) for name in names]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError('Expected distinct DeFormer sources')
    net = separator.model
    cfg, count = separator.cfg, net.n_slots
    # The official overlap-add allocates according to separator.cfg. Keep
    # net.cfg and the bottleneck's own slot count unchanged.
    separator.cfg = replace(cfg, sources=list(names))
    net.n_slots = len(ids)
    try:
        if hasattr(net, '_decode_slots'):
            bound = '_decode_slots' in vars(net)
            decode = net._decode_slots
            net._decode_slots = lambda slots, levels, indices: decode(
                slots, levels, [ids[i] for i in indices])
            try:
                yield
            finally:
                if bound:
                    net._decode_slots = decode
                else:
                    del net._decode_slots
        else:
            readout = net.upsamplers[-1]
            original = readout.slots
            readout.slots = torch.nn.ModuleList([original[i] for i in ids])
            try:
                # Selection is downstream of every interacting slot and FiLM.
                with net.bottleneck.register_forward_hook(lambda module, inputs, out: out[:, ids]):
                    yield
            finally:
                readout.slots = original
    finally:
        separator.cfg, net.n_slots = cfg, count


@contextmanager
def chunk_bottleneck(net, rows, mlp_tokens, zfturbo):
    """Split only independent sequences and position-wise MLP inputs."""
    if not mlp_tokens and (not rows or zfturbo):
        yield
        return
    import torch

    def chunked(forward, size, flatten=False):
        def run(x):
            data = x.reshape(-1, x.shape[-1]) if flatten else x
            if data.size(0) <= size:
                return forward(x)
            return torch.cat([forward(piece) for piece in data.split(size)], dim=0).reshape_as(x)
        return run

    # ZFTurbo ties its MLP chunk to the number of attention rows. To vary
    # these independently, use Meta's identical joint stack with local slices.
    saved = []
    previous_bottleneck = vars(net).get('_bottleneck')
    try:
        if zfturbo:
            rows = net.attention_chunk_rows
            net._bottleneck = lambda x: net.bottleneck(x)
        for block in net.bottleneck.blocks:
            layers = ((block.time_attn, rows, False), (block.freq_attn, rows, False),
                      (block.mlp, mlp_tokens, True))
            for layer, size, flatten in layers:
                if size:
                    saved.append((layer, vars(layer).get('forward')))
                    layer.forward = chunked(layer.forward, size, flatten)
        yield
    finally:
        for layer, previous in saved:
            if previous is None:
                del layer.forward
            else:
                layer.forward = previous
        if zfturbo:
            if previous_bottleneck is None:
                del net._bottleneck
            else:
                net._bottleneck = previous_bottleneck


def checkpointed_separator(separator, session):
    """Keep the upstream I/O and resampling. Only take over the batch loop."""
    import torch
    from deformer import Separator

    class Resumable(Separator):
        def separate_tensor(self, wav):
            length = self.cfg.segment_samples
            frames = wav.shape[-1]
            wave = torch.nn.functional.pad(wav.float().cpu(), (0, max(0, length - frames)))
            starts = self._window_starts(wave.shape[-1])
            weight = torch.hann_window(length, periodic=True).clamp_min(1e-2)
            result = torch.zeros(len(self.cfg.sources), *wave.shape, dtype=torch.float32)
            counter = torch.zeros(wave.shape[-1], dtype=torch.float32)
            first = session.begin(result, counter, names=list(self.cfg.sources), starts=starts,
                                  batch=self.batch_size, length=length, input_frames=frames,
                                  rate=self.cfg.sample_rate, overlap=self.overlap, blend='hann-periodic-0.01')
            for index in range(first, len(starts), self.batch_size):
                session.boundary()
                batch = starts[index:index + self.batch_size]
                chunks = torch.stack([wave[:, start:start + length] for start in batch]).to(self.device)
                estimates = self.model(chunks).float().cpu()
                for start, estimate in zip(batch, estimates):
                    result[..., start:start + length] += estimate * weight
                    counter[start:start + length] += weight
                session.commit(result, counter, index + len(batch))
            return (result / counter.clamp_min(1e-8))[..., :frames]

    return Resumable(separator.model, overlap=separator.overlap, batch_size=separator.batch_size)


class DeformerSeparator:
    session = None

    def __init__(self, args, device, bitrate, performance=None):
        self.args = args
        self.device = device
        self.bitrate = bitrate
        self.performance = performance or Inference.read('DEFORMER')
        self.batch = positive('DEFORMER_BATCH_SIZE', 1)
        self.zfturbo = args.get('lowmem', False)
        if self.zfturbo:
            self.batch = positive('DEFORMER_LOWMEM_BATCH_SIZE', 1)
        self.rows = positive('DEFORMER_ATTENTION_ROWS', 4) if os.getenv('DEFORMER_ATTENTION_ROWS') else None
        self.mlp_tokens = positive('DEFORMER_MLP_ROWS', 1) if os.getenv('DEFORMER_MLP_ROWS') else None
        self.low = os.getenv('DEFORMER_LOW_MEMORY', 'auto')
        if self.low not in ('auto', '0', '1'):
            raise ValueError('DEFORMER_LOW_MEMORY must be auto, 0 or 1')

    def load(self):
        from deformer import load_model, Separator
        from deformer.low_memory import MAX_ELEMENTS
        import torch
        timing.stage(timing.attempt_of(self), 'loading')
        model = load_model(checkpoint(self.args['checkpoint']), device=self.device)
        if (tuple(model.cfg.sources) != NATIVE or model.cfg.sample_rate != 44100
                or model.cfg.segment_samples != 176400 or model.cfg.audio_channels != 2):
            raise ValueError('Unexpected DeFormer model configuration')
        if self.zfturbo:
            model = lowmem_model(model, self.device)
        # This pinned revision enters a nested BF16 context for both HIP and
        # CUDA. Override only this job's instance, never global autocast state.
        if not callable(getattr(model, '_body_autocast', None)):
            raise RuntimeError('Unrecognized DeFormer precision API. Check the package revision.')
        # For GPU BF16 keep the original upstream body context intact.
        if self.performance.precision != 'bf16' or self.device == 'cpu':
            model._body_autocast = lambda x: self.performance.autocast(x.device.type)
        if self.performance.rotary == 'complex':
            from .rotary import configure_deformer
            configure_deformer(model)
        # Bound independent activation rows, never trim the four-second context.
        default = 2 ** 22 if self.device == 'cuda' and torch.version.hip else MAX_ELEMENTS
        self.slice_elements = int(os.getenv('DEFORMER_SLICE_ELEMENTS') or default)
        if self.slice_elements < 1:
            raise ValueError('DEFORMER_SLICE_ELEMENTS must be positive')
        strategy = 'ZFTurbo DeFormerLowMem' if self.zfturbo else 'Meta'
        LOG.warning('DeFormer %s, %s %s batch=%d overlap=%s slice_elements=%s', self.args['checkpoint'],
                    strategy, self.performance.precision, self.batch, self.args['overlap'],
                    self.slice_elements if self.low != '0' and not self.zfturbo else 'off')
        return Separator(model, batch_size=self.batch, overlap=self.args['overlap'])

    def infer(self, model, wave, rate, names=NATIVE):
        import torch
        from deformer.low_memory import low_memory
        timing.stage(timing.attempt_of(self), 'inferring')
        if self.session:
            model = checkpointed_separator(model, self.session)
        sliced = self.low != '0' and not self.zfturbo
        slices = low_memory(model.model, self.slice_elements) if sliced else nullcontext()
        with torch.inference_mode(), selected_decoder(model, names), slices, self.performance.kernels(self.device):
            with chunk_bottleneck(model.model, self.rows, self.mlp_tokens, self.zfturbo):
                output = model.separate(wave, rate)
        if set(output) != set(names) or any(t.shape != (2, wave.size(-1)) for t in output.values()):
            raise ValueError('Unexpected number of DeFormer channels or frames')
        return output

    def _render(self, source, destination, parts=None):
        from deformer import write_audio
        import torch
        attempt = timing.attempt_of(self)
        timing.stage(attempt, 'preparing')
        wave, rate = decode(source)
        mapping = groups(self.args['mode'])
        ext = output_format_to_ext(self.bitrate)
        if parts is not None:
            names = tuple(name for part in mapping if parts[part] for name in mapping[part])
            mapping = {'mix': names}
        required = tuple(name for group in mapping.values() for name in group)
        selected = required if parts is not None and os.getenv('SELECTIVE_DECODING', '1') == '1' else NATIVE
        cache = native_cache.enabled(self.performance)
        if self.session or cache:
            from deformer import inference
            from deformer.model import deformer
            package = Path(deformer.__file__).parent
            files = [__file__, inference.__file__, *sorted(package.glob('*.py')),
                     package.parent / 'low_memory.py', checkpoint(self.args['checkpoint'])]
            if self.zfturbo:
                from deformer_zfturbo import lowmem
                files.append(lowmem.__file__)
            config = dict(checkpoint=self.args['checkpoint'], rate=rate, overlap=self.args['overlap'],
                          batch=self.batch, low=self.low, zfturbo=self.zfturbo, policy=vars(self.performance),
                          settings={key: os.getenv(key) for key in ('DEFORMER_SLICE_ELEMENTS',
                                    'DEFORMER_SLOTS_PER_DECODE', 'DEFORMER_ATTENTION_ROWS', 'DEFORMER_MLP_ROWS')})
            geometry = dict(algorithm=1, length=176400, rate=44100, blend='hann-periodic-0.01',
                            overlap=self.args['overlap'], native=list(NATIVE))
            key = native_cache.identity(source, wave, self.device, 'deformer', config, files,
                                        geometry=geometry, evidence=self.session.identity if self.session else None)
            if self.session:
                self.session.verify()
        if cache:
            computed = False

            def compute():
                nonlocal computed
                computed = True
                return self.infer(self.load(), wave, rate)

            values = native_cache.cached(key, NATIVE, wave.size(-1), compute)
            sources = {name: torch.as_tensor(value) for name, value in values.items()}
            if not computed:
                timing.cache(attempt, 1, 0)
        else:
            sources = self.infer(self.load(), wave, rate, selected)
        if self.session:
            self.session.boundary()
        timing.stage(attempt, 'encoding')
        # One gain for the whole export, only when a bounded codec would clip.
        peak = 0.0
        for names in mapping.values():
            out = combine(sources, names)
            if not torch.isfinite(out).all():
                raise ValueError('Non-finite model output')
            peak = max(peak, out.abs().max().item())
            del out
        scale = max(1.0, peak / 0.999999) if ext != 'wav' else 1.0
        if scale > 1:
            LOG.warning('Applying common gain %.8f to avoid clipping in %s', 1 / scale, ext)
        parts_list = list(mapping.items())
        for position, (part, names) in enumerate(parts_list):
            if self.session:
                self.session.boundary()
            timing.stage_progress(attempt, position, len(parts_list))
            path = Path(destination) if parts is not None else Path(destination, f'{part}.{ext}')
            out = combine(sources, names)
            if scale > 1:
                out = out / scale
            if ext == 'wav':
                write_audio(path, out, rate)
            elif ext == 'flac':
                write_audio(path, out, rate, subtype='PCM_24')
            else:
                command = ['ffmpeg', '-nostdin', '-v', 'error', '-f', 'f32le', '-ar', str(rate),
                           '-ac', '2', '-i', 'pipe:0', '-b:a', f'{self.bitrate}k', str(path)]
                subprocess.run(command, input=out.T.contiguous().numpy().tobytes(), check=True)
            timing.stage_progress(attempt, position + 1, len(parts_list))
            del out

    def create_static_mix(self, parts, input_path, output_path):
        self._render(input_path, output_path, parts)

    def separate_into_parts(self, input_path, output_path):
        self._render(input_path, output_path)
