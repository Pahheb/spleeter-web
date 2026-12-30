FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

RUN mkdir -p /webapp/media /webapp/staticfiles
WORKDIR /webapp

# Install all dependencies
RUN apt-get update && apt-get install -y --no-install-recommends curl ffmpeg git libasound2-dev libsndfile-dev libhdf5-dev libmagic-dev

# For yt-dlp: https://github.com/yt-dlp/yt-dlp/issues/15012
COPY --from=denoland/deno:bin-2.5.6 /deno /usr/local/bin/deno

COPY requirements.txt requirements-spleeter.txt /webapp/
ARG CPU_WHEELS=0
ENV PIP_NO_CACHE_DIR=1
RUN pip install --upgrade pip wheel && \
    if [ "$CPU_WHEELS" = 1 ]; then pip install --index-url https://download.pytorch.org/whl/cpu torch==2.9.1 torchaudio==2.9.1; fi && \
    pip install -r requirements.txt
RUN pip install -r requirements-spleeter.txt --no-dependencies

# Hugging Face CLI
ENV HF_CLI_BIN_DIR=/usr/local/bin
RUN curl -LsSf https://hf.co/cli/install.sh | bash

ARG INSTALL_DEFORMER=0
COPY requirements-deformer.txt .
RUN if [ "$INSTALL_DEFORMER" = 1 ]; then python3.11 -m pip install --no-cache-dir -r requirements-deformer.txt; fi

ARG INSTALL_DEFORMER_LOWMEM=0
COPY scripts/install_deformer_lowmem.py scripts/
RUN if [ "$INSTALL_DEFORMER_LOWMEM" = 1 ]; then test "$INSTALL_DEFORMER" = 1 && python3.11 scripts/install_deformer_lowmem.py; fi

ARG INSTALL_STEM_FISSION=0
COPY requirements-stem-fission.txt scripts/install_stem_fission.sh ./
RUN if [ "$INSTALL_STEM_FISSION" = 1 ]; then sh install_stem_fission.sh cpu; fi

COPY . .

# Copy over entrypoint script
COPY api-entrypoint.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/api-entrypoint.sh && ln -s /usr/local/bin/api-entrypoint.sh /
ENTRYPOINT ["api-entrypoint.sh"]
