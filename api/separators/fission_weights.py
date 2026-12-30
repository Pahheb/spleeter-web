"""Verified files from facebook/stem-fission at the pinned Hugging Face revision."""
import hashlib
import os
from pathlib import Path
import time

SOURCE = "68b464ecb92f6d6b60747e52a46279b77e401db5"
REVISION = '42d524af9997186360cc6a5dcc227c6100ac178a'
FILES = {
    'stem-fission-dereverb-v1-Large-encoder-1b0c2502.pt': (3358700595,
        '1b0c2502a00881cf2d9448030fd36070159c257a52eabc74890b93ddbfa0e8eb'),
    'stem-fission-dereverb-v1-Large-separator-c089cc9b.pt': (275979659,
        'c089cc9b9369fda43719edb570abfd07ae90e8e97d4683e08dae66e0d6cf6528'),
    'stem-fission-v1-Large-bass-ebeedc44.pt': (259293690,
        'ebeedc44bbda1b64a4640c20b218326ae4bb34ce2ac99e070b604f1d72b54f5d'),
    'stem-fission-v1-Large-drums-d6cba0a7.pt': (259293975,
        'd6cba0a7d0a549e09a0ade99a0e9678b76b4d3e05b6840b868324fe23a35fac2'),
    'stem-fission-v1-Large-encoder-8045edcd.pt': (3358700595,
        '8045edcdb23bb2c459b9a8ffc6d4654a3938d0bc255d7e64f1b551ba56318269'),
    'stem-fission-v1-Large-vocals-9b7b98a7.pt': (259305076,
        '9b7b98a72ad7f755ece33f4487fbeaedb1675a5706ea5548097a0d4332ce6331'),
    'stem-fission-v1-Small-encoder-da2aaa09.pt': (1612655987,
        'da2aaa09c546e89a4cb7329797e0dc8c7430befb42652e62fe184f6b71b3ceee'),
    'stem-fission-v1-Small-separator-967e9642.pt': (161745483,
        '967e9642af28005e741453542be00846cccb0dbd58bff67c0164514f60ebcef3'),
}


def provision(name, boundary=lambda: None):
    import requests
    from filelock import FileLock

    size, expected = FILES[name]
    folder = Path(os.getenv('STEM_FISSION_DIR', '/var/lib/spleeter/stem-fission')) / REVISION
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    partial = target.with_suffix('.part')

    def valid(path):
        if path.is_symlink() or path.stat().st_size != size:
            return False
        with path.open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest() == expected

    def publish():
        partial.replace(target)
        fd = os.open(folder, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return target

    with FileLock(str(target) + '.lock', timeout=1800):
        boundary()
        if target.exists():
            if valid(target):
                return target
            raise ValueError(f'Corrupt {name}. Move the damaged file aside and provision again.')
        if partial.is_symlink():
            raise ValueError(f'Unsafe staging path for {name}. Move the link aside.')
        if partial.is_file() and valid(partial):
            return publish()
        if os.getenv('STEM_FISSION_OFFLINE') == '1':
            raise FileNotFoundError(f'Missing {name}. Provision revision {REVISION} before offline use.')
        url = f'https://huggingface.co/facebook/stem-fission/resolve/{REVISION}/{name}'
        for attempt in range(3):
            try:
                offset = partial.stat().st_size if partial.is_file() else 0
                if offset >= size:
                    offset = 0
                headers = {'Range': f'bytes={offset}-'} if offset else {}
                with requests.get(url, headers=headers, stream=True, timeout=(15, 60)) as response:
                    response.raise_for_status()
                    if response.status_code == 206:
                        if not response.headers.get('Content-Range', '').startswith(f'bytes {offset}-'):
                            raise ValueError(f'Invalid download range for {name}')
                    else:
                        offset = 0
                    with partial.open('ab' if offset else 'wb') as stream:
                        for index, chunk in enumerate(response.iter_content(2**20)):
                            if index % 16 == 0:
                                boundary()
                            stream.write(chunk)
                            if stream.tell() > size:
                                raise ValueError(f'Unexpected length for {name}')
                        stream.flush()
                        os.fsync(stream.fileno())
                if not valid(partial):
                    partial.unlink()
                    raise ValueError(f'Integrity check failed for {name}. Retry provisioning.')
                return publish()
            except requests.RequestException as exc:
                if attempt == 2:
                    raise RuntimeError(f'Cannot download {name} ({type(exc).__name__}). Check Hugging Face access.') from None
                time.sleep(2**attempt)
