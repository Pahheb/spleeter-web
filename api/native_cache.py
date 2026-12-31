"""Private, bounded, exact FP32 native stems. No encoded inputs or pickle on read."""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile

LOG = logging.getLogger(__name__)
ENTRY = re.compile(r'[a-f0-9]{64}-[a-f0-9]{64}\.f32')


# Milestone 2 added timing probes to these adapters without changing their
# generated audio, geometry or weights. Treat only those exact adapter file
# hashes as their validated base revision (eda59ae) so existing checkpoints and
# native cache entries remain usable after upgrade. Any other adapter change,
# weight, configuration or geometry still produces a different identity.
TIMING_ONLY_ADAPTER_DIGESTS = {
    # api/separators/deformer_separator.py
    'b13a346e789f4a6e9419b4989c2ad9f47b5664c2f80c533a1b17e21fc2eb3c0a':
        'db7255a138469bd44a3579324e59f10908b47ed48f8771ca9733e3adbd1c83ea',
    # api/separators/bs_roformer_separator.py
    '49c29a40782489ca823816aacf988c30b8408bd4e0b0c360c5dfb06c40f9c23e':
        '8955ff96c58b22b4b69c92aad07f27a2c2e0bb261ff972b44381b51439d6aec4',
    # api/separators/demucs_schedule.py
    '198b763d141aaf81f1cb0036e20f35a2ffc3c0d2a5f012142c32cb19d1c7126b':
        'da8445fad5f8491ca303e29e62ee38af5985c92e29a3263315298f38a16305e1',
    # api/separators/demucs_separator.py
    '4920b4553f944b6370c70324f55cbab152be7a8ccc94bd61ee59e94377f8c23a':
        '77f5345e18b34dc2740e28f7ad061946209fb936f255f837444b102c2cf77651',
    # api/separators/stem_fission_separator.py
    'c899c0553f283ee18a174ead4b0d53d49bd7d5c23866b119a6bdc7d7582fe553':
        '1948a5b262ef5a328cefd8eed0af54a61a1408322ff20ea4efc43c350354d7e2',
}

# cc05a95 contained the raw post-timing adapter files.  eda59ae contained the
# pre-timing files below.  Both revisions produced the same inference and
# checkpoint evidence apart from these exact timing-only adapter additions.
CC05_TO_EDA_ADAPTER_DIGESTS = dict(TIMING_ONLY_ADAPTER_DIGESTS)
EDA_TO_CC05_ADAPTER_DIGESTS = {
    eda: cc05 for cc05, eda in CC05_TO_EDA_ADAPTER_DIGESTS.items()
}


def digest(path):
    with open(path, 'rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def canonical_file_digest(path):
    """Return the compatibility-normalized digest for one identity input file."""
    value = digest(path)
    return TIMING_ONLY_ADAPTER_DIGESTS.get(value, value)


def canonical_identity(value):
    """Normalize exact timing-only adapter digests in persisted manifests."""
    if isinstance(value, dict):
        return {key: canonical_identity(item) for key, item in value.items()}
    if isinstance(value, list):
        return [canonical_identity(item) for item in value]
    if isinstance(value, tuple):
        return tuple(canonical_identity(item) for item in value)
    if isinstance(value, str):
        return TIMING_ONLY_ADAPTER_DIGESTS.get(value, value)
    return value


def enabled(policy):
    return bool(os.getenv('NATIVE_CACHE_DIR')) and policy.precision == 'fp32'


def identity(source, wave, device, model, options, files, *, geometry=None, evidence=None):
    from importlib.metadata import version
    import numpy as np
    import torch
    # The same input can decode differently across library revisions. Include
    # the actual samples too, without making a second full-length copy.
    pcm = np.asarray(wave)
    decoded = hashlib.sha256()
    for channel in pcm.reshape(-1, pcm.shape[-1]):
        for start in range(0, len(channel), 2**18):
            decoded.update(np.ascontiguousarray(channel[start:start + 2**18]))
    if options['policy']['rotary'] == 'complex':
        files = [*files, Path(__file__).parent / 'separators' / 'rotary.py']
    # Invalidate on changes to pinned weights, configuration, local adapter,
    # operator backend, precision or the shared execution policy.
    gpu = torch.cuda.get_device_properties(0) if device == 'cuda' else None
    if gpu and torch.version.hip and torch.cuda.tunable.is_enabled():
        # Include the actual loaded solutions, even for an external worker
        # configuration. Never reuse eager results as tuned FP32 predictions.
        options = dict(options, tuning=sorted(torch.cuda.tunable.get_results()))
    data = dict(source=digest(source), model=model, options=options,
                decoded=decoded.hexdigest(), shape=pcm.shape, dtype=str(pcm.dtype),
                dependencies={name: version(name) for name in (
                    ('demucs', 'torchaudio') if model in ('htdemucs', 'htdemucs_ft') else
                    ('torchaudio',) if model == 'deformer' or model.startswith('stem_fission_') else ('rotary-embedding-torch', 'einops'))},
                files=[canonical_file_digest(path) for path in files],
                policy=digest(Path(__file__).with_name('performance.py')),
                torch=torch.__version__, threads=torch.get_num_threads(),
                device=device, gpu=gpu.name if gpu else None,
                hip=torch.version.hip, cuda=torch.version.cuda)
    def key(item):
        return hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()

    if geometry is None:
        return key(data)
    # The 0015 adapters already included DeFormer overlap and the complete BS
    # YAML checksum. Read old entries only for that same algorithm and inputs.
    old = {'deformer': '8fbc3ba41ab94ea88246deae37dd00b17788bb6c1d720986f356ccb40c882177',
           'bs_roformer': 'de28a4fd907982a9ed935d89cba23802e377bff55cd03dcbf8b4ccffb6aed735'}
    # Only bridge the geometry produced by the 0015 code. A new parameter
    # (shifts, pass count, a new fade, etc.) must also prevent the fallback.
    from .stems import NATIVE
    original = {
        'deformer': dict(algorithm=1, length=176400, rate=44100, blend='hann-periodic-0.01',
                         overlap=options.get('overlap'), native=list(NATIVE)),
        'bs_roformer': dict(algorithm=1, length=563200, overlap=2, fade=56320, blend='linear',
                            native=['bass', 'drums', 'other', 'vocals', 'guitar', 'piano']),
    }
    # Exact adapter revisions verified against the 92a7692 default execution path.
    # No alias for other files, algorithm versions or custom geometry.
    if (model == 'bs_roformer' and geometry == original[model] and
            data['files'][0] == '8955ff96c58b22b4b69c92aad07f27a2c2e0bb261ff972b44381b51439d6aec4'):
        data['files'][0] = '4ae1d8aa4064c5103ec893052c657b13f7b44bcc7fd28296bfa10ddb359a6c8d'
    if (model.startswith('stem_fission_') and geometry.get('algorithm') == 1 and
            data['files'][0] == '1948a5b262ef5a328cefd8eed0af54a61a1408322ff20ea4efc43c350354d7e2'):
        data['files'][0] = '80b4fa6d827842c07658035ad37f2e562c7fa2fee803d0d9bfd721d42a1c7a9e'
    legacy = []
    cc05_files = [EDA_TO_CC05_ADAPTER_DIGESTS.get(value, value) for value in data['files']]
    cc05_data = dict(data, files=cc05_files)
    legacy.append(key(cc05_data))
    if geometry == original.get(model):
        legacy.append(key(dict(data, files=[old[model], *data['files'][1:]])))
    data['geometry'] = geometry
    if evidence is not None:
        evidence.update(json.loads(json.dumps(data)))
    legacy = legacy or None
    return key(data), legacy


class NativeCache:
    def __init__(self, path, limit):
        from filelock import FileLock
        self.root = Path(path) / 'native-v1'
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.limit = limit
        self.index = FileLock(self.root / 'index.lock')

    def _entries(self):
        return [p for p in self.root.glob('*.f32') if ENTRY.fullmatch(p.name)
                and not p.is_symlink() and p.is_file()]

    def _make_room(self, size):
        files = sorted(self._entries(), key=lambda p: p.stat().st_mtime_ns)
        used = sum(p.stat().st_size for p in files)
        for path in files:
            if used + size <= self.limit:
                break
            used -= path.stat().st_size
            path.unlink()

    def _read(self, key, names, frames, size):
        import numpy as np
        with self.index:
            self._make_room(0)
            for path in self._entries():
                if not path.name.startswith(key + '-'):
                    continue
                if path.stat().st_size != size or digest(path) != path.stem.split('-')[1]:
                    LOG.warning('Discarding invalid native cache entry')
                    path.unlink()
                    continue
                # Private copy-on-write mapping survives eviction on Linux and
                # prevents downstream tensor operations from changing the file.
                data = np.memmap(path, mode='c', dtype='<f4', shape=(len(names), 2, frames))
                path.touch()
                return dict(zip(names, data))
        return None

    def _write(self, key, names, frames, size, outputs):
        import numpy as np
        with self.index:
            # One writer owns staging, including cleanup after child termination.
            for path in self.root.glob('write-*.part'):
                path.unlink()
            if shutil.disk_usage(self.root).free < size + 256 * 1024**2:
                LOG.warning('Insufficient disk space for native cache')
                return
            self._make_room(size)
            sha = hashlib.sha256()
            with tempfile.NamedTemporaryFile(dir=self.root, prefix='write-', suffix='.part', delete=False) as handle:
                staging = Path(handle.name)
                try:
                    for name in names:
                        value = np.asarray(outputs[name])
                        if value.shape != (2, frames) or value.dtype != np.dtype('<f4'):
                            raise ValueError('Expected native FP32 stereo stems')
                        for channel in value:
                            for start in range(0, frames, 2**18):
                                chunk = np.ascontiguousarray(channel[start:start + 2**18])
                                if not np.isfinite(chunk).all():
                                    raise ValueError('Non-finite cache input')
                                sha.update(chunk)
                                handle.write(chunk)
                    handle.flush()
                    os.fsync(handle.fileno())
                    staging.replace(self.root / f'{key}-{sha.hexdigest()}.f32')
                    if os.name == 'posix':
                        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
                        try:
                            os.fsync(fd)
                        finally:
                            os.close(fd)
                finally:
                    staging.unlink(missing_ok=True)

    def get(self, key, names, frames, compute, legacy=None):
        from filelock import FileLock
        size = len(names) * 2 * frames * 4
        if size > self.limit:
            with self.index:
                self._make_room(0)
            return compute()
        # Bounded stripe locks coalesce identical misses, without holding the
        # eviction lock through inference. Different keys can compute in parallel.
        with FileLock(self.root / f'{key[:2]}.lock'):
            outputs = self._read(key, names, frames, size)
            if outputs is None and legacy:
                legacy_keys = legacy if isinstance(legacy, (list, tuple)) else [legacy]
                for legacy_key in legacy_keys:
                    outputs = self._read(legacy_key, names, frames, size)
                    if outputs is not None:
                        break
            if outputs is not None:
                LOG.info('Native FP32 cache hit')
                return outputs
            outputs = compute()
            try:
                self._write(key, names, frames, size, outputs)
            except OSError:
                LOG.warning('Could not persist native cache', exc_info=True)
            return outputs


def cached(key, names, frames, compute):
    from .performance import positive
    limit = positive('NATIVE_CACHE_MIB', 4096) * 1024**2
    try:
        cache = NativeCache(os.environ['NATIVE_CACHE_DIR'], limit)
    except OSError:
        LOG.warning('Could not open native cache, bypassing it', exc_info=True)
        return compute()
    started = False

    def once():
        nonlocal started
        started = True
        return compute()

    try:
        current, legacy = key if isinstance(key, tuple) else (key, None)
        return cache.get(current, names, frames, once, legacy)
    except OSError:
        if started:
            raise
        LOG.warning('Could not read native cache, bypassing it', exc_info=True)
        return compute()


def lookup(cache, key, names, frames):
    """Read one complete prediction group without forcing a full-model miss."""
    try:
        return cache._read(key, names, frames, len(names) * 8 * frames)
    except OSError:
        LOG.warning('Could not read native prediction group', exc_info=True)
        return None


def publish(cache, key, names, frames, values):
    size = len(names) * 8 * frames
    if size <= cache.limit:
        try:
            cache._write(key, names, frames, size, values)
        except OSError:
            LOG.warning('Could not persist native prediction group', exc_info=True)
