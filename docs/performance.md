# Inference performance

For the local cutover, rollback and interrupted-job procedures, see [deploying the performance release](performance-release.md).

## Choosing a mode

New BS-RoFormer and Meta DeFormer jobs use **Optimized (FP16)** on the validated native gfx1103 ROCm worker. CPU, CUDA, other ROCm targets, ZFTurbo LowMem, Demucs and Spleeter use FP32. The result row reports the precision actually selected by the worker. If the worker falls back to CPU or lacks eligible FP16 support, the job uses FP32.

Both mix creation forms offer **Reference (FP32)** when the configured worker supports both choices. FP32 gives greater numerical fidelity. Listening equivalence has not been established. The choice applies to that job and can change on the next job without restarting Docker. Existing mixes keep their original metadata, and historical rows with no recorded precision display no precision badge. New jobs store their selection (or automatic worker policy) and the resolved precision separately.

On ROCm both precisions keep automatic attention dispatch and complex rotary embeddings by default. FP32 uses PyTorch SDPA, because the tiled FP32 prototype was slower, and skips compilation unless the worker is explicitly configured for the validated reference graph. Static mixes still decode only the requested independent outputs. The shared encoder, joint separator, native context and overlap stay the same. STFT, inverse STFT and overlap-add remain full precision.

To try the performance settings, append `-f docker-compose.performance.yml` last, or set `SPL_PERFORMANCE=1` when using `scripts/local-compose` or `scripts/library`. The latter operates on your library. Use a **distinct preview project, data directory and image tag** for tests. The example below builds the checkout. It does not import an existing library.

```bash
export SPL_PROJECT=performance-example LOCAL_TAG=performance-example
export SPL_DATA_DIR="$HOME/.local/share/$SPL_PROJECT" SPL_MEDIA_DIR="$HOME/.local/share/$SPL_PROJECT/media"
export NGINX_PORT=127.0.0.1:18552 NGINX_PORT_SSL=127.0.0.1:18553
export ROCM_RENDER_DEVICE=/dev/dri/renderD128 ROCM_ARCH=gfx1103 SEPARATION_DEVICE=rocm
export DEFORMER_ZFTURBO=1 SPL_PERFORMANCE=1
scripts/local-compose init
scripts/local-compose rocm build api celery-slow frontend nginx
scripts/local-compose rocm pull redis
scripts/local-compose rocm up -d --no-build --pull never
```

Open http://127.0.0.1:18552/ once the frontend has built and the API is ready. Choose the target and render node for your actual GPU. See [ROCm setup](rocm.md) and [DeFormer licensing and installation](deformer.md). For a single job, choose Reference (FP32) in the form. To make FP32 the deployment-wide default, set `DEFORMER_PRECISION=fp32` and `BS_ROFORMER_PRECISION=fp32`, then recreate the API and slow worker after draining jobs so the form reflects the new default. The FP16 option remains available on validated workers. Set both variables to `auto` to restore backend-based defaults.

For original numerical comparisons, explicitly use reference rotary and attention, and disable selective decoding, compilation, native caching and external tuning. The benchmark CLI retains its reference defaults when tuning variables are unset.

For the optional FP32 transformer mode, start with the reference worker in the preview and run the following. On a new volume, the measured startup penalty took about 13 BS windows to recover. Later jobs can reuse the compiled artifacts. The CPU and NVIDIA images have no requirement for this compiler.

```bash
export BS_ROFORMER_COMPILE=transformer
export BS_ROFORMER_PRECISION=fp32 BS_ROFORMER_ATTENTION=reference BS_ROFORMER_ROTARY=reference
scripts/local-compose rocm up -d --no-build --pull never --no-deps api celery-slow
```

Set `BS_ROFORMER_COMPILE=off` and repeat the same worker command to disable compilation. The optional overlay uses a separate volume for Inductor, Triton and MIOpen. Protect that volume as executable code. Keep separate projects for distinct worker builds. If a compiled job fails, check the compiler, free disk space, the device and the worker logs before retrying in eager mode.

## Choosing a separation

For the shortest tested six-output job, select BS-RoFormer and the six-stem guitar and piano variant. For DeFormer choose S for speed, or M for the quality-oriented checkpoint. Choose 4-stem for vocals, drums, bass and other, 6-stem to separate guitar and piano, or 12-stem to keep every native instrument. DeFormer runs the full joint separator in each mode. Choose a static mix to save just the selected combination, or a dynamic mix to keep separate tracks and adjust playback later. Start at batch one and 0.5 overlap. Leave the optional ZFTurbo switch off initially. Try it if memory is tight.

Start with a short local clip. The four-second DeFormer-S test still took about 21 seconds per warm window on the 780M. With half overlap each further window contributes two seconds of new audio. For critical listening, compare a quiet stem in FP32 before deciding whether mixed precision is suitable. The timing runs used an external temperature guard for the isolated benchmarks. It is not part of the service. Run one GPU job across all projects at a time and monitor the system during long jobs.

## Controls

| Option | Scope and behavior |
| --- | --- |
| `DEFORMER_PRECISION`, `BS_ROFORMER_PRECISION` | `auto` defaults to FP16 on the validated ROCm policy and FP32 elsewhere. `fp32` or `fp16` set the deployment preference. Explicit job selections override the preference within supported hardware. BF16 is available in the offline benchmark and legacy worker configuration. |
| `DEFORMER_ATTENTION`, `BS_ROFORMER_ATTENTION` | `reference` preserves math SDPA on HIP and native dispatch elsewhere. `native` uses PyTorch dispatch. `auto` prefers native fused kernels for eligible mixed ROCm layouts, then tries the tiled kernel. It keeps math available. Other devices and FP32 use native dispatch in auto. `math`, `flash`, `efficient`, `aotriton` and `ck` are strict probes. A preference for an AMD library does not prove which kernel executed. |
| `tiled` attention | Explicit ROCm FP16/BF16 only. Requires the worker's Triton. All keys participate in a stable online softmax, using FP32 maxima, denominator, dot accumulation and output accumulator. Only dense 64-channel inference heads with default scaling, zero dropout and no mask qualify. Other calls take native math. Check the per-pass call and fallback counts. A compilation or GPU fault should be investigated, never hidden with a silent precision switch. |
| `ROCM_TUNING_FILE` | Unset by default. Local trusted TunableOp CSV for FP32 BS and DeFormer on ROCm. Replays recorded algorithms only, with online search disabled. Missing or incompatible files produce an error. |
| `BS_ROFORMER_COMPILE` | `off` by default. `transformer` opts into repeated transformer compilation on the ROCm worker with reference attention, rotation and FP32. Keep compilation disabled on other workers. Compilation increases first-job time and requires writable, trusted private cache storage. |
| `DEFORMER_ROTARY`, `BS_ROFORMER_ROTARY` | `reference` or `complex`. The latter caches FP32 phases on the model instance and rotates channel pairs using complex multiplication. It also works in FP32, with small differences in rounding. |
| `DEFORMER_SLICE_ELEMENTS` | Meta activation limit. HIP default 4,194,304. Keep `DEFORMER_LOW_MEMORY=auto` to use slicing. |
| `DEFORMER_SLOTS_PER_DECODE` | ZFTurbo independent decoder group size, default 1. Never removes a shared slot. |
| `DEFORMER_ATTENTION_ROWS` | Independent bottleneck sequences per call. Defaults to Meta's slicing or 4 for ZFTurbo. Meta's element cap still applies. |
| `DEFORMER_MLP_ROWS` | Set a positive number of independent token positions. ZFTurbo otherwise derives this from its attention chunk. |
| `DEFORMER_BATCH_SIZE`, `DEFORMER_LOWMEM_BATCH_SIZE`, `BS_ROFORMER_BATCH_SIZE` | Separate batch controls. Default 1 on the ROCm deployment and for both DeFormer variants. Requires more than one window to matter. |
| `NATIVE_CACHE_DIR`, `NATIVE_CACHE_MIB` | Unset to disable. Set directory to `/var/cache/separation/stems` in the performance overlay for a private, persistent worker cache. Default capacity 4096 MiB. |

### Lossless cache

A cache miss with caching enabled deliberately computes **all** native FP32 stems so subsequent static requests, output modes and codecs can reuse them. The lookup is before model construction. Mixed precision bypasses this cache. Inputs are hashed locally. The identity includes content, checkpoint and code digests, model settings, device, PyTorch build and execution policy. The cache contains stem-major planar stereo little-endian float32 data. SHA-256 integrity checks, private staging and atomic rename protect readers. Per-key striped locks coalesce concurrent misses and a short index lock serializes eviction and publication. Use a trusted local Linux filesystem that supports these operations.

Treat the cache as private **audio**. Deleting a song in the UI does not delete its cached arrays. Eviction uses least-recently-used file timestamps. A five-minute 44.1 kHz recording takes about 1.18 GiB for twelve stereo channel pairs. Keep capacity small or leave the cache off for sensitive material. The cache contains no encoded media or serialized Python objects. Never publish it. The model volume is separate and stays intact.

## Reproducing the measurements

Build the preview worker first or use an existing matching worker image. The benchmark launcher mounts the current API, settings and scripts read-only. It runs one disposable worker without networking, database or live media bindings. Supply a **private copy** of the weights and a locally authorized audio file. Run from the checkout in Bash. Do not run these commands against a live media directory. An example with an existing Docker model volume follows.

```bash
export BENCH_DIR="$(mktemp -d)" BENCH_IMAGE="spleeter-local/rocm:$LOCAL_TAG"
export ROCM_RENDER_DEVICE=/dev/dri/renderD128 BENCH_THREADS=8 BENCH_MEMORY=18g
mkdir "$BENCH_DIR/models"
# Set MODEL_VOLUME to your populated model volume, INPUT to one local recording
docker volume inspect "$MODEL_VOLUME" >/dev/null &&
docker run --rm --pull never --network none --entrypoint sh \
  --mount "type=volume,source=$MODEL_VOLUME,target=/source,readonly" \
  -v "$BENCH_DIR/models:/copy" "$BENCH_IMAGE" \
  -ec 'cp -a /source/deformer /source/bs_roformer /copy/'
ffmpeg -v error -nostdin -ss 60 -i "$INPUT" -map_metadata -1 -vn -ac 2 -ar 44100 \
  -c:a pcm_f32le -t 4 "$BENCH_DIR/4.wav"
set -o pipefail
for model in deformer_s deformer_m bs_roformer_6s; do
  scripts/performance-bench rocm python3.11 -m api.benchmark "$model" /bench/4.wav \
    --device rocm --runs 1 --profile --save-output "/bench/$model.npy" \
    2>&1 | tee "$BENCH_DIR/$model.log"
  scripts/performance-bench rocm python3.11 -m api.benchmark "$model" /bench/4.wav \
    --device rocm --runs 1 --precision fp16 --attention auto --rotary complex --reference "/bench/$model.npy" \
    2>&1 | tee "$BENCH_DIR/$model-fast.log"
done
python3 scripts/benchmark_summary.py "$BENCH_DIR"/*.log
```

Use new log and array names on each trial. Keep the same source, model and overlap for each pair. A longer file requires a new matching reference. Use `--runs 0` for a single cold pass, `--stems vocals` to compare a static selection against a full reference, or `--lowmem --slots 2 --attention-rows 4 --mlp-rows 8192` for a ZFTurbo run. Use the CPU worker image with `scripts/performance-bench cpu`, `--device cpu`, `--threads N` and optionally `BENCH_CORES` for CPU affinity. Check the host topology first. For measured cache writes and verified repeated WAV exports run `scripts/performance-bench rocm python3.11 -m scripts.benchmark_cache bs_roformer_6s /bench/4.wav --device rocm`.

The benchmark emits JSON. Load excludes the device probe. End-to-end includes model load, decode, first inference, shape and finiteness checks and FFmpeg float WAV encoding. The warm median excludes codecs. `--profile` instruments only the first pass with nested CPU clocks or HIP stream events. Times include host stalls and tracing overhead. Inclusive timings overlap. Raw sample comparisons precede export. Relative RMS equals relative L2 over aligned arrays. The additional reference RMS, peak adjacent error change and maximum per-channel DC error help identify quiet outputs, discontinuities and bias. Spectral L2 is the relative norm of differences in 2048-frame Hann-windowed FFT magnitudes. SER is signal-to-error power in dB. A zero denominator yields null for undefined dB metrics. `--truth` accepts aligned native stereo NumPy stems for SI-SDR. Do not interpret agreement with a reference as perceptual quality or ground-truth separation accuracy.

For kernel inspection, replay recorded layouts using `python3.11 -m scripts.profile_sdpa /bench/deformer_s.log` inside the benchmark worker. Use `--external-profiler` for rocprofv3 instead of nesting profilers. To reproduce the bounded attention tile search, append `--first-layout --modes math tile-32-32-4 tile-64-32-4 tile-64-64-4 tile-128-32-8` to the layout replay on ROCm. The standalone probe also permits FP32 for comparison. The worker does not use tiled FP32. To trace the whole model, prefix the benchmark command inside the worker with `rocprofv3 --kernel-trace --memory-copy-trace --output-format csv -d /bench/trace --`. Keep raw traces private. For a separate memory and dispatch profile, replace `--profile` with `--operator-profile` on a short clip. Only use the following test on a compatible isolated HIP machine.

```bash
scripts/performance-bench rocm TILED_HIP_TESTS=1 SEPARATION_AUDIO_TESTS=1 DEFORMER_AUDIO_TESTS=1 \
    sh -ec 'mkdir -p sqlite frontend/assets && python3.11 manage.py test api'
```

### Component and tuning experiments

Run the following with the same private directory as above. The first call compiles repeated BS transformer modules and times the backend separately. Repeat with a new log name and the same cache to measure restart cost. The compiler experiment requires a working C++ toolchain in the container. `--compile ff` selects feed-forward layers, `--compile fusion` and `--compile bottleneck` target DeFormer components. Avoid whole-bottleneck compilation on a memory-constrained device. Unrolling a full sliced graph can take substantial host resources. Never mix compiler and profiler trials.

```bash
scripts/performance-bench rocm python3.11 -m api.benchmark bs_roformer_6s /bench/4.wav \
    --device rocm --compile transformer --runs 2 --reference /bench/bs_roformer_6s.npy
for op in joint mlp fusion convolution gemm; do
    scripts/performance-bench rocm python3.11 -m scripts.benchmark_ops "$op"
done
scripts/performance-bench rocm MIOPEN_FIND_MODE=NORMAL python3.11 -m scripts.benchmark_ops convolution
scripts/performance-bench rocm python3.11 -m scripts.benchmark_ops gemm --blas cublaslt
scripts/performance-bench rocm PYTORCH_TUNABLEOP_NUMERICAL_CHECK=1e-5_1e-5 \
    python3.11 -m scripts.benchmark_ops gemm --projections --tune /bench/proj.csv
scripts/performance-bench rocm python3.11 -m api.benchmark bs_roformer_6s /bench/4.wav \
    --device rocm --runs 1 --tuning-file /bench/proj.csv --reference /bench/bs_roformer_6s.npy
```

[PyTorch TunableOp](https://docs.pytorch.org/docs/2.15/cuda.tunable.html) stores version and device validators in its CSV. Generate it locally for the target worker. Recreate it after library or device changes. `--tuning-file` disables online searching. Unlisted shapes retain the library default. The operator harness limits tuning to selected linear projections. It avoids candidate searches over giant attention matrices. See also [PyTorch backend selection](https://docs.pytorch.org/docs/2.15/backends.html) and [MIOpen find modes](https://rocm.docs.amd.com/projects/MIOpen/en/latest/how-to/find-and-immediate.html).

To use the tested tuning table in the **preview**, copy it into the running preview worker's persistent volume. Use a unique filename for this worker build. Do not copy the table across device or library changes. Recreate it offline with the commands above. Keep the table private.

```bash
export ROCM_TUNING_FILE=/var/cache/separation/projections-v1.csv
scripts/local-compose rocm cp "$BENCH_DIR/proj.csv" "celery-slow:$ROCM_TUNING_FILE"
scripts/local-compose rocm up -d --no-build --pull never --no-deps celery-slow
```

Unset `ROCM_TUNING_FILE` and repeat the worker command to disable replay. The native cache identity includes the enabled numerical solutions. If upgrading the stack, return to the reference settings and benchmark again before enabling a new table.

On a shared-memory APU use a single worker, batch one and the default activation cap first. Measure available system RAM, memory pressure and KFD allocation separately. Host RSS, GTT and PyTorch device allocations overlap. Never add them to estimate available capacity. Watch temperatures and clock changes between runs. Repeated thermal throttling or low memory makes aggressive settings unsuitable. The launcher serializes runs per directory and applies an 18 GiB host memory limit and a 30-minute timeout by default. These limits cannot prevent an accelerator driver hang. Keep the desktop idle and save work before testing.
