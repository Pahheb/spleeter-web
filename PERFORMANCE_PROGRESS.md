# Performance work log

## Reproduction anchor

Branch `feature/performance` only. Base `integration/deformer-rocm` at 5ec94e6. Original worktrees and running services stay untouched. Benchmarks use offline disposable containers, a private checkpoint copy, an 18 GiB container limit, no live database or media mount, and a single local stereo upload excerpt (60 s offset, 44.1 kHz). Never publish inputs, raw output arrays, weights or traces. Baseline uses the unmodified API snapshot. Keep FP32, model context, overlap, checkpoints and sample rate fixed.

Local resume from the performance worktree: private files in `../perfdata`. Inspect `docker ps --filter name=perf-780-` and tails of the latest logs before resuming. `BASE=1 bash ../perfdata/run bs0 python3.11 -m api.benchmark bs_roformer_6s /bench/4.wav --device rocm --runs 1 --save-output /bench/bs0.npy` records baseline to bs0.log. Never overwrite completed runs. Omit BASE for working sources. Default local ROCm image f64a397, 8 threads, native gfx1103. PyTorch allocation and process RSS overlap on this APU.

## Work queue

1. Establish matched baselines and component/shape profiles.
2. Validate attention, precision, slicing, thread settings, selective decoding, compilation and operator tuning individually.
3. Add a separate bounded lossless cache. Validate combinations and other checkpoints, regressions, docs and branch-only publication.

## Baseline in progress

Verified isolated ROCm worker on the Radeon 780M with PyTorch 2.15.0+rocm10.2.0. BS 6 at 5ec94e6, 4 s private excerpt, batch 1, overlap factor 2, 1101 frames. Load 1.872 s, decode + first 13.961 s, end-to-end 16.042 s, warm 13.637 s, peak GPU allocation 6800.65 MiB, RSS 3447 MiB. All six finite stereo outputs saved privately. HIP reported missing CK grouped convolution library and system tuning DB. The first run could not create the JIT kernel directory. Created the private parent for future runs. Monitor in ../perfdata/monitor.log samples every 2 s.

Next: s0 on the frozen API via /bench/profile_model.py (first pass instrumented, warm untouched), then probe recorded SDPA shapes. Keep first-run instrumentation separate from throughput claims.

## Component diagnostics (initial progress 9b519b0)

First S pass in the frozen worker, 13,160 nested stream event intervals, 145.05 s including cold kernels. Exclusive SDPA 54.42 s, Linear 39.59, ConvTranspose2d 19.58, Conv2d 10.67, Conv1d 4.42, rotary 7.07, norms 4.47. Inclusive decoder 42.19 s, joint bottleneck 87.35, feed-forward 21.90. Check the warm pass separately. The hot APU briefly reached 100 C. A private guard now pauses *only* disposable perf-780 containers at 98 C and logs pause/resume times in guard.log. Do not mix paused times with unpaused samples.

Implemented --profile, --threads, --runs 0, FP32 reference comparison on both devices, per-stem errors, bounded spectral comparison, optional aligned SI-SDR. Two synthetic tests passed offline. Real layout replay in scripts/profile_sdpa.py; use a separate invocation with --external-profiler under rocprofv3. Next inspect bsprof, attn and roctrace logs before selecting backends. Runtime is HIP 7.17.26434, Triton 3.9.0. No new packages.
