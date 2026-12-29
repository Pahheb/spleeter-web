"""Install only the optional, pinned ZFTurbo inference adapter in a worker image."""
import hashlib
from pathlib import Path
import sysconfig

import requests

REVISION = '83d87ed6b557a8779f784fad1f7ed99dcf04db4f'
BASE = f'https://raw.githubusercontent.com/ZFTurbo/Music-Source-Separation-Training/{REVISION}/models/deformer'
DIGESTS = {
    'lowmem.py': '81f07a333de1c28d490b24638de0a455cd98c547402e2d3c78cd210cbe10baa9',
    'LICENSE': '1b0556efdc7e72b17b706c041002c6cdc1e0aa257f5e5676ea0f887b2f0854ec',
    'NOTICE.md': 'a7c5d07e15c7cab47bf7f3681b25f56fc9e6827b0e8359e26040e0afbad5d4bc',
}


def install():
    files = {}
    for filename, digest in DIGESTS.items():
        response = requests.get(f'{BASE}/{filename}', timeout=(15, 60))
        response.raise_for_status()
        if hashlib.sha256(response.content).hexdigest() != digest:
            raise RuntimeError(f'Unexpected SHA-256 for ZFTurbo {filename}')
        files[filename] = response.content

    # These imports resolve to the identical files in our pinned Meta package.
    # Keep both dependencies separate without copying a second model tree.
    files['lowmem.py'] = files['lowmem.py'].replace(b'from .blocks import', b'from deformer.model.blocks import')
    files['lowmem.py'] = files['lowmem.py'].replace(b'from .deformer import', b'from deformer.model.deformer import')
    files['NOTICE.md'] += (f'\nSpleeter Web uses only lowmem.py from {BASE}/lowmem.py. '
                           'Two imports point to the separately installed Meta package.\n').encode()
    target = Path(sysconfig.get_path('purelib')) / 'deformer_zfturbo'
    target.mkdir(exist_ok=True)
    for name, content in files.items():
        (target / name).write_bytes(content)


if __name__ == '__main__':
    install()
