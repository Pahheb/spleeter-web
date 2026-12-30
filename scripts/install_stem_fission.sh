#!/bin/sh
# The ROCm environment already has vendor builds. Never let pip replace them.
set -eu
py=python3.11
if [ "$1" != rocm ]; then
    "$py" -m venv --system-site-packages /opt/fission
    py=/opt/fission/bin/python
    "$py" -m pip install --index-url "https://download.pytorch.org/whl/$1" torch==2.11.0 torchaudio==2.11.0
fi
"$py" -m pip install --no-deps -r requirements-stem-fission.txt
"$py" - "$1" <<'PY'
import sys
import torch
import torchaudio
import stem_fission
for module in torch, torchaudio:
    assert tuple(map(int, module.__version__.split('.')[:2])) >= (2, 11)
assert ('rocm' if torch.version.hip else 'cu128' if torch.version.cuda else 'cpu') == sys.argv[1]
PY
