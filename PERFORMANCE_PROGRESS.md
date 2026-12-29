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
