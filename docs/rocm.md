# AMD inference on Linux

This optional backend replaces only `celery-slow`. The GPU uses the host amdgpu driver and the kernel compute interface. The API, Redis, frontend, Nginx and import worker need no compute devices. Spleeter uses the CPU TensorFlow Estimator path. Leave the ROCm overlays out for a normal CPU or NVIDIA deployment.

For [Stem Fission](stem-fission.md), enable `SPL_STEM_FISSION=1` during both build and startup. This keeps the original AMD wheels. Review the [thermal observations](performance-results.md#stem-fission-on-radeon-780m) before running inference on integrated graphics.

## Before building

Save other work before the first GPU probe. There are [780M hang reports](https://github.com/ROCm/TheRock/issues/1264) and [7840HS crash reports](https://github.com/ROCm/TheRock/issues/9146). A container timeout cannot guarantee recovery of a desktop sharing that GPU. Check [AMD's device list](https://github.com/ROCm/TheRock/blob/main/SUPPORTED_GPUS.md) and [installation instructions](https://rocm.docs.amd.com/projects/ai-ecosystem/en/latest/frameworks/pytorch/install.html). Package availability does not certify every host OS, kernel or firmware combination.

```bash
lspci -nnk | grep -EA3 'VGA|Display'
ls -l /dev/kfd /dev/dri/renderD*
id
grep -HE 'gfx_target_version|drm_render_minor' /sys/class/kfd/kfd/topology/nodes/*/properties
command -v rocminfo && rocminfo | grep -E 'gfx[0-9]'
command -v amd-smi && amd-smi list
docker version
docker compose version
```

Match the render minor and target from the same GPU node. For example, `110003` on Phoenix corresponds to `gfx1103`. You need Docker access, usable device nodes and their numeric group IDs. The overlay supplies supplementary groups and only the selected render node and KFD. It requires neither privileged mode nor an alternate kernel driver. Do not spoof the architecture with an HSA override.

## Build and probe

For a fresh, separate checkout with an empty media directory, the following Bash example uses a 780M. Substitute your device and architecture. The original Nginx script can rename the SSL template in that checkout. Keep your live database, library and project name separate during validation.

```bash
export ROCM_ARCH=gfx1103 ROCM_RENDER_DEVICE=/dev/dri/renderD128
export RENDER_GID=$(stat -c %g "$ROCM_RENDER_DEVICE")
export VIDEO_GID=$(getent group video | cut -d: -f3)
export LOCAL_TAG=amd-preview ENABLE_CROSS_ORIGIN_HEADERS=1
export NGINX_PORT=127.0.0.1:18502 NGINX_PORT_SSL=127.0.0.1:18503
export SEPARATION_DEVICE=rocm
dc=(docker compose -p amd-preview -f docker-compose.yml -f docker-compose.build.yml
    -f docker-compose.build.local.yml -f docker-compose.build.cpu.yml
    -f docker-compose.rocm.yml -f docker-compose.build.rocm.yml
    -f docker-compose.prod.yml -f docker-compose.prod.selfhost.yml)
"${dc[@]}" config --images
"${dc[@]}" pull redis
"${dc[@]}" build api celery-slow frontend nginx
"${dc[@]}" run --rm --no-deps --entrypoint python3.11 celery-slow -m api.devices --device rocm
"${dc[@]}" up -d --no-build --pull never
"${dc[@]}" logs -f celery-slow
```

Open http://127.0.0.1:18502. The API and fast worker use the same local backend tag. CPU wheels reduce the size of that image. To stop the test stack use `"${dc[@]}" stop`. Keep its volumes. Only use the ROCm overlay with locally built worker images. Another AMD target needs its own build and tag.

The AMD worker uses Ubuntu 24.04, Python 3.11 and a separate environment. [AMD's stable wheel index](https://stable.repo.amd.com/rocm/whl-next/) supplies `torch[device-<arch>]` 2.15.0+rocm10.2.0, torchaudio 2.11.1+rocm10.2.0 and ROCm 10.2.0. The independent AMD wheel numbers are intentional. Check both device packages after changing these pins. The build reuses the other application pins and excludes only the original torch pair. CPU and CUDA retain the 2.9.1 pair. The existing `--no-dependencies` Spleeter installation still reports metadata conflicts for TensorFlow, tensorflow-io-gcs-filesystem and Typer in `pip check`. The CPU smoke test is therefore important. Do not let a resolver silently replace the legacy application stack.

## Device policy

The slow worker reads the per-family setting first, then `SEPARATION_DEVICE`, then legacy `CPU_SEPARATION` (1 selects CPU and 0 selects NVIDIA). The AMD overlay sets the global default to `auto`. An explicit `rocm` or `cuda` request fails on a missing or mismatched runtime. `auto` warns and selects CPU on a failed operator probe. An error after inference starts fails that job. Retry on CPU when appropriate.

| Setting | Meaning |
| --- | --- |
| `SEPARATION_DEVICE` | `auto`, `cpu`, `cuda` or `rocm` |
| `DEMUCS_DEVICE`, `BS_ROFORMER_DEVICE` | Optional family overrides with the same choices |
| `DEFORMER_DEVICE` | Same override when the optional adapter is present |
| `SPLEETER_DEVICE` | Defaults to `cpu`. `auto` also resolves to CPU. GPU requests return an error |
| `CELERY_SLOW_QUEUE_CONCURRENCY` | Leave at 1 for a shared GPU |
| `BS_ROFORMER_ACCUMULATION_DEVICE` | `auto` accumulates on CPU for HIP. `cpu` or `device` forces a choice |
| `DEMUCS_SEGMENT_SIZE` | Optional positive integer seconds subject to model limits. Leave unset for the trained defaults |

Use `DEMUCS_DEVICE=cpu "${dc[@]}" up -d --no-build --pull never --no-deps celery-slow` to recreate just that worker after draining its queue. Use `SEPARATION_DEVICE=cpu` and clear family overrides to force CPU. With missing device nodes, omit both ROCm overlays and rebuild the CPU worker instead. Docker cannot map missing devices, even for auto mode.

[PyTorch HIP semantics](https://docs.pytorch.org/docs/main/notes/hip.html) use `torch.cuda` and a `cuda` tensor device. The worker distinguishes HIP from NVIDIA by the build metadata. A fresh interpreter checks FP32 matrix multiplication, 1D and 2D convolution, FFT, forward and inverse STFT and attention against CPU references. It logs the device, architecture, memory and backend. AMD attention uses mathematical SDPA. The process exits after each job. Revocation stops its process group, including encoder children on Linux. Per-project volumes retain kernel caches.

## Reliability and limits

* Confirm the actual runtime in worker logs. A missing MIOpen tuning database or optional CK library can trigger slower paths. The first call may involve considerable kernel compilation. If a probe fails, check the device paths, groups and wheel architecture before retrying.
* The 780M shares physical memory with applications. Available GTT, GPU allocator statistics and host RSS overlap. Avoid adding these counters together. For out-of-memory errors keep one job and one inference batch, move BS-RoFormer accumulation to CPU, consider fewer Demucs shifts and try CPU. Do not change precision to mask an error.
* BS-RoFormer and Demucs process segments with CPU-resident song data. The six-stem BS-RoFormer test includes complex spectral operations. The older BS-RoFormer filename is accepted only with the verified matching checkpoint hash and a corresponding config.
* Demucs v3 can run faster on CPU on short tracks. Measure before choosing a family override. No FP16 or BF16 performance mode is enabled. Spleeter 2.4.2 relies on old Estimator APIs. A compatible TensorFlow ROCm stack for this GPU has not been validated. Vulkan would require a separate deployment and operator port and is outside this backend.

## Reproducible benchmarks

Run `python3.11 -m api.benchmark --help` inside the worker. Use a private, local directory with an audio file named `input.wav` and free space for raw references. Warm the model cache beforehand if measuring cold loads without download time. The following example compares the same worker's CPU and HIP paths with one shift.

```bash
bench=(run --rm --no-deps -v "$PWD/../private-benchmark:/bench" --entrypoint python3.11 celery-slow -m api.benchmark)
for model in htdemucs htdemucs_ft hdemucs_mmi mdx_extra bs_roformer_6s; do
    "${dc[@]}" "${bench[@]}" "$model" /bench/input.wav --device cpu --runs 3 --shifts 1 --reference "/bench/$model.npy"
    "${dc[@]}" "${bench[@]}" "$model" /bench/input.wav --device rocm --runs 3 --shifts 1 --reference "/bench/$model.npy"
done
```

The CPU run refuses to overwrite a reference. Use the same input, model, options and precision for both runs. Compare JSON records for load time, first pass including decode, warm median, real-time factor, wall time through float WAV encoding, maximum process RSS and peak allocated/reserved GPU bytes. The device probe, application startup and queue wait are outside the measured interval. GPU timing synchronizes explicitly. Lower real-time factors are better. Divide CPU median by GPU median for speedup. Inspect per-stem errors and finite checks alongside speed. Keep all raw arrays private because they contain reconstructible audio.

For local synthetic operator tests in a worker environment, run `SEPARATION_AUDIO_TESTS=1 python3.11 manage.py test api.test_devices`. These cover silent Demucs input, mono duplication and overlapping stereo segments without downloading weights.
