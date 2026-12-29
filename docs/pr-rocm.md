## Motivation

Run the existing PyTorch separators on compatible AMD Linux devices while keeping the default CPU and NVIDIA images independent of AMD packages.

## Changes

* Build a dedicated slow worker from AMD stable architecture-specific wheels. Pass KFD, one render node and numeric group IDs only to that worker.
* Select devices globally or by model. Distinguish CUDA and HIP, verify real FP32 operators and explain auto fallback or explicit device failure.
* Use mathematical HIP attention, segmented Demucs inference, bounded GPU accumulation for BS-RoFormer, and mono adaptation for the stereo checkpoint. Isolate accelerator initialization in a fresh process with cancellation checks.
* Add lightweight CPU regression tests, an optional hardware probe and a synchronized benchmark CLI. No schema changes or user interface changes.

The branch includes the common separation runner and works without DeFormer. The original PyTorch pair remains pinned at 2.9.1 for CPU and NVIDIA. Only the AMD worker uses the separately pinned AMD 10.2.0 torch and torchaudio builds. Existing upstream licenses apply. No external weights are included.

## Reviewer steps

1. Follow `docs/rocm.md` to set `ROCM_ARCH`, render device and group IDs. Build with the local CPU overlays, `docker-compose.rocm.yml` and `docker-compose.build.rocm.yml`.
2. Run `python3.11 -m api.devices --device rocm` in the slow worker and inspect the operator log. In a device-free test container verify `auto` warns and explicit `rocm` fails.
3. Create a short Demucs mix and a mono BS-RoFormer six-stem mix. Verify the backend, output lengths and cancelled-job cleanup.
4. Use `python3.11 -m api.benchmark` on matched CPU and GPU inputs. Run `SEPARATION_AUDIO_TESTS=1 python3.11 manage.py test api` for synthetic audio and device policy checks.

## Validation and limitations

Nine local tests passed. A Radeon 780M with native gfx1103 ran the operator suite and four Demucs families plus six-stem BS-RoFormer. Recorded short-excerpt warm ratios were 1.34× for BS-RoFormer, 1.32× for htdemucs, 1.39× for htdemucs_ft, 0.74× for hdemucs_mmi and 0.77× for mdx_extra. All reported pairs had finite equal-length stereo output. On a 192.087 s recording with one seeded shift, htdemucs took 37.55 s on CPU and 25.24 s on ROCm for warm inference (1.49×). Maximum absolute sample error was 2.98e-6.

This is validation on one device. The AMD runtime logged missing optional tuning files. Spleeter remains on CPU and still uses upstream's TensorFlow dependency overrides. Neither NVIDIA hardware nor a complete AMD compatibility matrix was available. No screenshots apply to this worker-only change.
