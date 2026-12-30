# Performance work log

## Current state

The local benchmark queue finished. The sections below are a chronological log. Earlier pending jobs, guard commands and next steps are historical. See [measurements](docs/performance-results.md), [reproduction](docs/performance.md) and the final handoff at the end of this file before starting work. Only the performance branch has been changed.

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

## Layout replay and precision pilots (profiler dee06ee)

Frozen S warm 113.461 s, 6200 MiB allocated, 2098 MiB RSS, finite. A shell wrapper was edited while running and reported a stray -v after Docker completed. JSON and full private s0.npy precede that message. BS profiled repeat matched bs0.npy exactly. BS stream breakdown 38.6% SDPA, 38.8% Linear, 15.35% rotary, 2.56% norms, 1.33% GELU. Mask estimators inclusive 4.22%. Scripts now handle the leading progress bar on the first BS shape. Across eight real layouts × three types PyTorch Profiler showed math under auto, no efficient or AOTriton kernel and no CK SDPA. rocprofv3 CSV is private in roc/. Triton online FP32 softmax prototype rejected (140–242 ms vs 65 ms for S 2088 tokens). Mixed 64×32 tiles look promising (10 vs 74 ms S FP16, 23 vs 509 ms BS time axis). Need end-to-end checks.

First naive BS BF16 pass at 9.555 s was unacceptable (max error 0.451). Rotary position generation must remain FP32. Retest bsbfpos. CPU pilot in ROCm wheel stopped after thousands of OpenBLAS/OpenMP warnings. Use dedicated CPU worker lowmem-ci with OPENBLAS_NUM_THREADS=1, check cputemps.log for cooling pauses. Use manage.py test, as unittest alone misses Django setup. Seven performance and audio tests pass offline. Next: verify bsfp16, bsbfpos, cpu8p and implement opt-in accelerated tiles; then selective heads, tuning, cache and remaining validation.

## Mixed-precision kernels (controls 577578b)

BS 6 FP32 warm 13.637 s / 6801 MiB. Math FP16 10.196 s; BF16 with corrected rotary positions 10.198 s (max 0.00809 vs 0.451). Opt-in tiled FP16 4.291 s / 1606 MiB, max absolute 0.001018, worst relative L2 0.00750. Tiled BF16 4.341 s, max 0.00827. rocprofv3 rockernel confirmed 24 _dense_attention kernels, 327.57 ms, 7714 total dispatches and 39.62 ms of copies across the entire process. Six HIP tests passed including tails, both dtypes and mask fallback. CPU PyTorch 2.9.1 8 physical cores 16.464 s FP32, 13.706 s BF16. CPU 6 threads 18.676 s. Keep reduced precision optional.

Next inspect sb (upstream autocast), st, bsone, sone and remaining CPU logs. For GPU tests run TILED_HIP_TESTS=1 SEPARATION_AUDIO_TESTS=1 python3.11 -m unittest api.test_performance in the disposable worker. For a trace use rocprofv3 --kernel-trace --memory-copy-trace --output-format csv -d /bench/rocfull -- python3.11 -m api.benchmark bs_roformer_6s /bench/4.wav --device rocm --precision fp16 --attention tiled --runs 0 --reference /bench/bs0.npy with a new output directory.

## Selective decoder milestone (tiled commit 210f758)

The static path selects requested native names only after all joint slots interact. Meta narrows the bottleneck output and readout list on the job instance, ZFTurbo maps native IDs at _decode_slots, BS skips unneeded mask MLPs and iSTFTs. Original full path available with SELECTIVE_DECODING=0. CPU synthetic checks passed, including multiple windows per batch, both DeFormer implementations, reordered and single mask subsets, and all BS grouping modes. Reproduce real comparisons via --stems vocals --reference /bench/{s0,bs0}.npy with the corresponding model. Real bsone and sone queued. First BF16 S had thermal pauses and concurrent CPU test work, use it for numerical checks only. Next implement bounded exact cache, independent tuning controls and compilation probes.

## Profile cleanup and S timing (selection fbebe60)

Fixed cleanup interaction between profile_window, Meta low_memory and the ZFTurbo selector. Original sb failed after computation with AttributeError during profiler cleanup; only use sb2 for BF16 reference. Both synthetic selectors now run with profiling enabled. BS vocals-only 13.093 s vs 13.637, bit-exact. S tiled FP16 996 tiled calls, zero fallbacks, first 58.90 s including compilation and thermal pauses, warm 27.465 s unpaused vs 113.461. Max absolute 0.000703, worst relative L2 0.07134 on a quiet stem; main drums, bass, vocals, e_guitar SER 61–66 dB. Keep opt-in. Pending cache, thread, M, low-memory and compilation tests.

## Lossless native cache (profile fix dd37d63)

Opt-in NATIVE_CACHE_DIR with a 4096 MiB default bound uses all native outputs in FP32, skips model construction on hits and bypasses reduced precision. Locked, atomic, checksum-verified storage outside media, with copy-on-write mapping, LRU and a private namespace. Full output on enabled misses intentionally trades first static latency for cross-mode reuse. Six targeted tests passed including concurrent cold misses, invalidation, partial selection with profiling, cache corruption and 12-stem WAV to six-stem static FLAC reuse. Real timing queued via python3.11 -m scripts.benchmark_cache bs_roformer_6s /bench/4.wav --device rocm. First successful official S BF16 body pass sb2 114.86 s with cooling and some test overlap, max error 0.00599, quiet-stem relative L2 up to 0.582 against FP32. Retain private sb2.npy for comparison. Next check CPU 4/16, sone, m0, bscache and tune low-memory parameters.

## Slicing controls (cache badf850)

Matched FP32 DeFormer-S vocals-only is bit-exact and peaked at 4557 vs 6200 MiB of GPU allocation. Single pass took 112 s with cooldowns, no clean throughput comparison. CPU 4/6/8/12 warm BS FP32 26.09/18.68/16.46/17.94 s. Independent attention rows, MLP token count, decoder slots and batch overrides preserve defaults and passed the CPU synthetic selector tests (cputest4). Use --lowmem --slots 2 --attention-rows 4 --mlp-rows 8192 for a conservative candidate. Activation slicing remains a separate Meta setting. m0 started at 17:39 UTC in the offline queue; do not repeat it if m0.npy exists. Next: cache timing, BS component compilation and tuning, remaining real comparisons, longer tests and documentation.

## Resume checkpoint after 3835b9d

Published only feature/performance at 3835b9d to the authenticated personal fork. No live changes. Added uncommitted component compiler trials, operator harness, a candidate complex rotary path and an opt-in last overlay. CPU, CUDA and ROCm Compose config checks passed with SPL_PERFORMANCE off and on. Do not select candidates before measuring. Current thermal guard automatically pauses only perf-780 containers until queued kernels drain. Check ../perfdata/guard.log, monitor.log and cputemps.log. Do not interrupt a guard during a pause. Recheck docker ps --filter name=perf-780- before starting anything; offline run wrappers serialize with flock on job.lock.

Local queue, 17:44 UTC: m0 baseline in flight. Inspect newest logs, run python3 scripts/benchmark_summary.py ../perfdata/*.log and check for errors. Scheduled names bscache (cache harness), bsff/cpuff (--compile ff), cpu16, sbt/sft (S BF16 tiled and FP16 math), mt (M FP16 tiled), zst (S LowMem), bsrot/bstrot/strot (complex rotary), stslice (8 Mi elements), stzf (2 slots, 4 rows, 8192 MLP), op{gemm,lt,tune,convolution,normal,mlp,joint,fusion}, bs16ref/bs16t/bs16b (16 s 1/2 batch), cpurot/cpubfrot. Jobs in a series wait for previous jobs. Re-run only missing or failed cases; private run script rejects duplicate log names. For CPU: CPU=1 THREADS=8 IMAGE=spleeter-local/deformer:lowmem-ci CORES=0,2,4,6,8,10,12,14 bash ../perfdata/run NAME OPENBLAS_NUM_THREADS=1 python3.11 -m api.benchmark bs_roformer_6s /bench/4.wav --runs 1 --reference /bench/cpu8p.npy. For GPU: bash ../perfdata/run NAME python3.11 -m api.benchmark deformer_s /bench/4.wav --device rocm --precision fp16 --attention tiled --runs 1 --reference /bench/s0.npy. Add --rotary complex for the candidate. Replace NAME with a new run ID. Private data stay outside Git. When completely idle create ../perfdata/endmonitor to terminate the two private monitoring loops.

Outstanding: validate rotary before keeping it, finish longer and other checkpoint runs, review precision errors and profiler, hardware-specific tests, full Django checks, docs tables, final diff review and fast-forward push. Preserve 5ec94e6 in other worktrees.

## Resumed trial results and compiler repair

The earlier queue completed before resumption. Never rerun those matched references. For BS 6, 16 s FP32 first 67.626 s / 6801 MiB, tiled FP16 21.661 / 1606 MiB, batch 2 21.602 / 2534 MiB. S on two overlapping windows took 277.730 s, 86.041 s and 113.889 s respectively with thermal pauses. No larger batch default. M first pass 394.328 s / 7048 MiB FP32 vs 111.918 s / 6430 MiB tiled FP16. Cache verified, 15.956 s write vs 0.920 s hit, identical WAV samples. CPU 16 threads 18.469 s. Best observed physical-core count remains 8.

Both BS feed-forward compile trials originally failed in the Inductor cache pickler on yt-dlp's no_Cryptodome lazy module. Deferred its imports to the two download paths and validator. Mocked offline metadata/download and validation tests pass. bsff2 succeeded on ROCm (two graphs, 1.871 s backend compilation, 13.398 s warm vs 13.637 eager). CPU retry cpuff2 queued. optune failed from numerical-check syntax, use 1e-5_1e-5 in optune2. Active guard and monitor restarted at 22:14 UTC. Additional trials paper0, paperfast, paper_adv0, paper_advfast, mfast, s6fast, s32rot, bs16fast, cpusuite, bstrans and bsops/bsfastops in the serial queue.

## Rotary reuse (compiler import fix 4f7f8bd)

Complex multiplication with cached FP32 phases, enabled only by request. BS FP32 11.940 s vs 13.637, worst absolute difference 1.16e-6. Tiled FP16 + complex rotation 2.369 s warm vs 4.291 without rotary reuse, peak 1405 MiB. On the 16 s clip, 12.515 s vs 67.626 s for baseline (5.40× first inference). S tiled warm 20.775 vs 27.465, peak 4100 MiB vs 6200 baseline. Quiet channels still have larger relative errors, so reference remains the default. CPU FP32 rotary run had cooldowns and cannot justify a default. Additional 16 s and 6 s checks compare raw output. Native GPU M layout probes also used math under auto, CPU profiler confirmed aten::_scaled_dot_product_flash_attention_for_cpu.

## Exact cache invalidation (rotary e4fbd80)

The cache now also hashes the actual decoded PCM in bounded blocks, the model implementation and operator package versions. The cache bypasses permission errors without re-running failed inference. New identity, failure-path and corruption tests passed. cpusuite ran 45 tests (one HIP-only skip), Django system and migration consistency checks passed. The previous bscache result predates this identity expansion. Verify bscache2 before final delivery.

M combined first pass 99.071 s including cooldowns and warm 51.719 s, 6443 MiB peak, worst absolute error 0.000603. bstrans compiled 24 BS transformer modules into four graphs, 38.366 s backend compile time and 9.211 s warm FP32. bstrans2 will check restart cost. Inspect hiptests2 and the remaining serial queue before publication.

## Automatic SDPA selection (cache hardening 7c66044)

Mixed ROCm auto checks the real layout for native fused kernels, tries tiled dense attention and falls back on unsupported shapes or Triton compiler rejection. It does not mask device errors. Keep native for a PyTorch-only comparison. bsauto used tiled for all 24 calls per pass, 2.393 s warm over two repeats, max error 0.00142. The full isolated HIP suite hiptests2 passed 46/46, including both mixed dtypes, actual sequence lengths, masking, native preference and rejection fallback. First two-window S combined trial s6fast 74.287 vs 277.730 s, both with cooling. CPU S BF16 108.762 s first with pauses and instrumentation, max error 0.00594 vs GPU FP32.

The GPU sensor briefly peaked at 105 C. A tighter private guard and monitor replaced the old ones at 22:27 UTC. Pause thresholds are now 94 C GPU or 97 C Tctl, sampled every 0.6 s. To terminate when all jobs are idle, use touch ../perfdata/finishmonitor (supersedes endmonitor). No host power or clock changes. Future agents should check the queue and these thresholds before any new benchmarks.

## Compiler, tuning and dispatch experiments (automatic attention 2ac8c31)

Additional tools support first-pass operator profiling, compiler setup/backend timers and graph counts, offline GEMM tuning and read-only TunableOp selection, actual window counts and private log summaries. The CPU base image lacks g++. A disposable derivative with g++ demonstrated a 16.795 s compiled feed-forward warm pass vs 16.464 s eager. Removed only that temporary image. Run the Django tests in workers, because the host Python lacks Celery. Full CPU and HIP runs passed before the latest worker log and compile option. Recheck after those edits.

bsops and bsfastops captured dispatch and allocation. Results now in docs/performance-results.md (draft). Offline optune2 measured 2.66–2.80× GEMM speedups. bsreplay loaded three solutions, first 13.030 s and warm 15.004 s including a pause. projtune saved 11 validated solutions. Compare bsproj, bsprojrot, bsprojtrans and sproj before deciding on replay. sauto completed with 20.788 s warm, 0.00649 aggregate relative L2 vs Meta BF16. Draft results regenerate from private logs using PYTHONPATH=. python3 ../perfdata/aggregate.py (replaces tables below Detailed runs only).

Queue at 22:35 UTC: s32rot, tilesfinal, cpus32, zsrow/zsslot/zsmlp, bstrans2, bscache2, paper_advfast, defaulttests, bsworkercompiled and tuning trials. Preserve every completed log. Next check worker compilation after restart and cache, run final tests, review documentation and fast-forward only the performance branch.

## Layout sweep and later queue (benchmark tools 4b80860)

Pushed through 4b80860 to the personal performance branch. The final profiler sweep in tilesfinal reproduced FP32 tiled regressions (S 153.62 vs 64.93 ms, BS 915.63 vs 390.8 ms) and confirmed 64 × 32 with 4 warps for both mixed cases. s32rot complete, maximum absolute error 6.77e-7 but no clear FP32 speedup, 114.405 s warm with thermal pauses. Aggregate sauto relative L2 0.000816 vs s0. Residual RMS 0.0000693, peak adjacent difference change 0.000449. Added residual step and DC checks plus optional worker transformer compilation and corrected precision logs, awaiting final validation.

As of 22:41 UTC cpus32 running. Do not duplicate queued cases. Watch using python3 ../perfdata/times.py cpus32 zsrow bstrans2 paper_advfast bsproj bsprojrot and inspect logs for defaulttests, bsworkercompiled, hipfinal, cpufinal, bscache2 and sproj. Rebuild the draft tables after the queue. The final monitoring stop file is ../perfdata/finishmonitor. Keep generated benchmark data private.

## Worker logging and CPU control (tooling 4b80860)

The inference child now logs effective precision, SDPA and rotary policy instead of an unconditional FP32 claim. defaulttests system check and migration check passed. The lightweight suite ran 48 tests with 18 opt-in skips and no failures. cpus32 and cpusbf first passes took 166.848 and 108.762 s, 7632 and 5692 MiB RSS, with 24 and 6 pauses respectively. bstrans2 reused Inductor artifacts across workers, 1.032 s backend time vs 38.366 s cold, 4 graphs and no additional graphs across two repeats. Observed 12.509 s first, 10.996 s warm with thermal pauses. Next check bsworkercompiled with the actual cache export wrapper, then finalize tuning and regression results.

## Optional compiled transformer (logging 1d6d92a)

Worker BS_ROFORMER_COMPILE=transformer now permits only reference precision, attention and rotation on ROCm. Off by default. A freshly started real worker used four cached graphs (1.071 s backend time), wrote six outputs in 15.965 s and repeated from exact native FP32 cache in 1.224 s, identical outputs with no model reconstruction. The compiled and eager cache identities are distinct. No change to CUDA/CPU configuration. Paper and Paper Adv matched stereo shape with all finite samples, first-pass ratios 1.97× and 2.11× for FP16 tiled + complex with thermal pauses. Worst relative L2 0.133 and 0.129. Keep experimental.

## Audio quality checks (worker compilation a4d546b)

Added bounded residual step, per-channel DC error and reference RMS measurements. Synthetic coverage includes a jump exactly on a spectral chunk boundary. Both final worker suites passed Django checks and migration consistency. hipfinal ran all 48 tests, cpufinal passed 46 with the two live HIP tests skipped. defaulttests already checked the ordinary test mode. Remaining work is to evaluate the full-model projection trials, LowMem parameter variations, verify bscache2 and publish the final tables and controls.

## Tuned FP32 replay (residual checks 63e1e17)

Offline projection table bsproj 10.835 s warm vs 13.637, worst absolute difference 1.25e-6. bsprojrot warm 10.773 and bsprojtrans 8.081 s with pauses. Optional ROCM_TUNING_FILE only for ROCm FP32 DeFormer and BS. No online searches. Native cache identity now includes the loaded solutions. workerreplay used two fresh api.inference children with transformer compile and a table, identical WAV exports and one FP32 cache entry, maximum error 1.11e-6 vs original FP32. Final HIP suite passed 49/49 and CPU 47 with two HIP-only skips. All six CPU, CUDA and ROCm overlay configuration checks passed. bscache2 completed in 16.226 s vs 0.981 s hit. No GPU or container configuration was applied to the live library.

Built a separate private, loopback-only preview from the performance checkout with its own model copies and isolated media, queue and database. Home and model endpoint HTTP 200. Local launcher is ../perfdata/preview, separate from the public tree. Retain the preview for user use. The remaining sproj trial overlaps the preview image build, so cannot establish a controlled speedup. Once the queue drains, end only the benchmark monitors and regenerate numerical tables.

## Deployment controls (projection replay 8cfd560)

Use SPL_PERFORMANCE=1 to append the optional final overlay in scripts/local-compose. Keeps all existing service configuration intact when unset. Local preview verification showed SEPARATION_DEVICE=rocm, both precisions fp16, both rotations complex, both attention policies auto, batch 1, overlap 0.5 and worker concurrency 1. This is a private preview choice. Published defaults stay FP32.

## Final validation and handoff (overlay e3c01dc)

All scheduled trials are complete. The last S tuned FP32 pass took 153.965 s with 18 pauses and a concurrent preview build, maximum error 6.47e-7. It did not establish a speedup. The benchmark monitors finished and no benchmark containers remain. No host configuration or live project was changed. The new isolated preview has separate data and no automatic restart policy. The local launcher successfully started it after a reboot. Both the homepage and the model endpoint returned HTTP 200, and the worker reported ready.

The final regression runs were hipreplaytests (49 passed, including live tiled HIP tests) and cpureplaytests (47 passed, two HIP tests skipped). Both worker checks and migration dry runs succeeded. All real checkpoint results are in the detailed tables. Keep mixed precision optional. Ground truth, subjective listening, long complete songs on the optimized models and NVIDIA device measurements remain unverified. A new measurement should use the reference and candidate on the same local input with temperature monitoring. Do not mix thermal pauses into sustained throughput claims.

Resume by checking git status, git log 5ec94e6..HEAD and the remote feature/performance head. For a local preview use ../perfdata/preview ps, then ../perfdata/preview up for mixed mode or ../perfdata/preview fp32 for reference after draining jobs. Stop with ../perfdata/preview stop. Do not relaunch the historical queue. The private aggregate table generator can be rerun as PYTHONPATH=. python3 ../perfdata/aggregate.py after an intentional new trial. All raw arrays and traces stay outside Git. To repeat from a fresh clone use the benchmark guide. The next optional work would be supervised full-song validation and a listening comparison, then matched tests on another GPU. No upstream submission or live cutover is part of this branch.

## Release-readiness review

Ran six-stem inference on the requested private eight-second excerpt. The original source remained untouched. BS-RoFormer completed original FP32 (27.258 s), optimized FP32 (23.971 s) and optimized FP16 (5.727 s). Reference and candidate outputs remained stereo and aligned. Per-stem error, quiet output and boundary statistics are in the release section of docs/performance-results.md. Native cache testing was separate (26.220 s on a cold export, 0.933 s for an identical repeat with model construction forbidden). Cache identity tests now cover model, checkpoint, overlap, attention and rotation, and exclude mixed precision from reuse.

The historical 105°C sensor was the Radeon’s amdgpu edge sensor. Abort cutoffs were 88°C edge or 92°C CPU Tctl and 4 GiB available memory, with 200 ms host sampling. All DeFormer GPU comparisons and a four-core CPU S reference crossed the guard and were stopped. Do not retry the same DeFormer conditions as a routine benchmark. Native GPU activity, clock states, GTT, VRAM and free RAM were logged locally. Only the private aggregate measurements are published.

Commits 240bb68 and f568565 add offline recovery and cache isolation regression coverage. Killed a disposable container after it claimed a mix, reopened that database, verified that report-only had no effect and explicitly marked the row failed. The source record survived. The recovery command requires every separation worker for that database to be stopped before applying an update. Re-submission starts inference from the beginning. Existing queued and done records are preserved.

Django check and migration consistency passed. The worker suite ran 51 tests with two HIP-specific skips. The isolated production snapshot verified 1,045 files, 162 tracks and 164 dynamic mixes. A separately built release-check stack served all 162 tracks on a private port from the migrated SQLite file and reflinked media. Its recovery dry run showed no stranded mixes. Stopped the check stack and confirmed the live endpoint still answered. This rehearsed the new environment and rollback boundary. The original production project and database stayed in service.

Private reproduction files are in ../perfdata/release and the release-* logs. Review existing artifacts before repeating benchmarks. Deployment, interruption handling and rollback instructions are in docs/performance-release.md. DeFormer sustained thermal behavior is the remaining release limitation on this laptop.

## Promoted to the integration branch

Merge 3471909 brings the validated performance history through a5c4d98 into integration/deformer-rocm. The annotated integration-before-performance tag points to 5ec94e6. Standalone DeFormer, ROCm and performance branches remain available. The integration worktree retains its prior local Nginx template changes.

Backend commit eb49c6f adds requested precision, effective precision and migration 0015. The slow worker persists effective precision once its child reports a policy. Historical rows retain blank precision fields. Creation-time precision is part of mix uniqueness. An implicit request still detects matching legacy and recovered mixes. Model options and precision are separate, so the render queue can carry both without rewriting checkpoint or recovery metadata. Commit c2332f5 adds the shared selector to both forms and the effective-precision badge.

Defaults on validated gfx1103 with ROCm and Triton are FP16 for Meta DeFormer and BS-RoFormer, automatic SDPA, complex rotation, batch one and one GPU worker. Reference FP32 on that worker keeps complex rotation, automatic native SDPA, selective static decoding and bounded accumulation. Mixed precision cannot hit the exact FP32 native cache. CPU and unvalidated backends use FP32 for new jobs. LowMem stays unchecked and is FP32 when selected. The offline benchmark retains the original numerical reference. Optional trained operator tables, compilation and private lossless cache remain deployment controls.

The CPU suite ran 57 tests with 2 HIP-only skips. The HIP suite passed all 57 tests. Django checks and migration consistency passed. The frontend production build and ESLint on changed forms passed. Migrating the isolated old library verified 1,045 files, 162 tracks and all 164 dynamic mix rows with their original blank precision metadata.

Two real six-stem BS-RoFormer jobs used the same preview worker consecutively, automatic FP16 then explicit FP32, and reported the matching effective precisions. GPU edge peaked at 74°C and 78°C respectively. The DeFormer-S real preview job was stopped at 88°C GPU edge under the established thermal guard. Earlier real DeFormer comparisons and their numerical limitations remain documented. The interrupted preview record was marked failed with the recovery command. No new sustained DeFormer or listening-equivalence claim follows from this pass.

The isolated precision preview uses its own Compose project and database. Production remained in service. Use docs/performance-release.md for exact cutover and rollback. This integration head is the intended base for feature/persistent-render-queue.
