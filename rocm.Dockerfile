# The slow worker alone carries the AMD userspace. Use the host amdgpu driver.
FROM ubuntu:24.04
COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 UV_PYTHON_INSTALL_DIR=/opt/python UV_NATIVE_TLS=true
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl git ffmpeg libsndfile1 libmagic1 libnuma1 libgomp1 libdrm-amdgpu1 \
    build-essential && rm -rf /var/lib/apt/lists/* && \
    uv venv --seed --python 3.11 /opt/worker
ENV PATH="/opt/worker/bin:${PATH}"
WORKDIR /webapp
ARG ROCM_ARCH
COPY requirements-rocm.txt .
RUN case "$ROCM_ARCH" in gfx[0-9]*) ;; *) echo "Set ROCM_ARCH to your AMD LLVM target"; exit 1 ;; esac && \
    pip install --index-url https://stable.repo.amd.com/rocm/whl-next/ \
        -r requirements-rocm.txt "torch[device-${ROCM_ARCH}]" && \
    pip show "amd-torch-device-${ROCM_ARCH}" "rocm-sdk-device-${ROCM_ARCH}"
COPY requirements.txt requirements-spleeter.txt .
RUN sed -E '/^(torch|torchaudio)==/d' requirements.txt > worker.txt && \
    pip install -c requirements-rocm.txt -r worker.txt && \
    pip install --no-deps -r requirements-spleeter.txt
ENV HF_CLI_BIN_DIR=/usr/local/bin
RUN curl -LsSf https://hf.co/cli/install.sh | bash
COPY requirements*.txt .
ARG INSTALL_DEFORMER=0
RUN if [ "$INSTALL_DEFORMER" = 1 ]; then pip install -c requirements-rocm.txt -r requirements-deformer.txt; fi
ARG INSTALL_DEFORMER_LOWMEM=0
COPY scripts/install_deformer_lowmem.py scripts/
RUN if [ "$INSTALL_DEFORMER_LOWMEM" = 1 ]; then test "$INSTALL_DEFORMER" = 1 && python3.11 scripts/install_deformer_lowmem.py; fi

ARG INSTALL_STEM_FISSION=0
COPY requirements-stem-fission.txt scripts/install_stem_fission.sh ./
RUN if [ "$INSTALL_STEM_FISSION" = 1 ]; then sh install_stem_fission.sh rocm; fi

COPY . .
ENTRYPOINT ["./celery-slow-entrypoint.sh"]
