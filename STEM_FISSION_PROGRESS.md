# Stem Fission progress

Started from 091b7ce, including the persistent queue and all integration work. Target only the isolated precision preview. Keep logs and raw signals outside Git in ../perfdata/fission. Use the existing 88°C GPU, 92°C CPU and 4 GiB available memory abort limits. Avoid further heavy DeFormer trials on this laptop.

## Investigation

Meta source 68b464ecb92f6d6b60747e52a46279b77e401db5, weights 42d524af9997186360cc6a5dcc227c6100ac178a. The preview has Python 3.11.14, AMD torch 2.15.0 and torchaudio 2.11.1 on ROCm 10.2.0. Use the waveform API and FFmpeg. Use the official encoder and separator including all refinement passes, with a durable boundary after a whole window. Small and Dereverb have no iterative passes. Large and Dereverb encoders differ. Next validate installation and Small.

## Provisioning

The pinned optional ROCm package imported with the original AMD wheels. Both Small weights passed size and full SHA-256 verification. The first unpaced four-second BF16 trial loaded in 0.835 s and stopped at 88°C GPU before completion. Use benchmark-only pacing for an isolated reference. Never infer speed or quality from an aborted run.

## Small and reference schedule

The official Python runtime passed four tests including all six distinct variant/preset pairs, mono lengths 1, 88201 at 48 kHz, 352800 and 530003 samples using cheap deterministic substitute forwards. Exact FP32 equality against upstream overlap-add. A layer-paced GPU trial and a bounded SDPA trial reached the existing thermal cutoff. Investigate smaller independent frame groups and obtain an official CPU reference before any further GPU testing.

## Worker, queue, native prediction reuse and vocal jobs

Small BF16 with independent SDPA batches and bounded axial and spectral rows completed the guarded 4 s synthetic ROCm test in 28.106 s with explicit benchmark cooling. GPU allocation peaked at 3,471,178,240 bytes. Official CPU BF16 completed under a one-core quota and cooling in 126.338 s. Cross-backend relative L2 on Other was 0.000671. The nearly silent three estimates had relative errors 0.40–0.52 and RMS errors under 0.000009. This is a compatibility check on synthetic noise and a sweep. A two-thread CPU attempt hit 92°C. All eight weights verified. Large Medium BF16 bass on the GPU hit 88°C despite pacing, with no valid output. No repeated identical trials.

Added immutable effective plans, the single worker path, independent native groups, durable snapshots of partial hits, and validated vocal input references. The choices migration alters no stored values. Seven targeted tests passed including manual restart gating, cache eviction during pause, complete residual reconstruction, and vocal source protection. Next verify preview operation, real comparison and lifecycle tests.

## Interface

The dynamic mix dialog offers Dereverb with an explicit input selector for uploads and existing vocal results. Both mix dialogs expose the distinct presets and worker-supported precisions. Webpack production build, queue and Fission React tests, changed-file ESLint and TypeScript with the existing relaxed catch flag passed in the preview frontend image.

## Bounded memory and preview

Bounded only independent SDPA batches, axial batches, spectral frames and stride-one 3x3 convolution tiles with a one-frame halo. Small CPU operator checks compare real initialized upstream blocks to their tiled evaluations including attention bias. Nine targeted tests passed, including WAV, MP3 and FLAC publication and Dereverb ZIP. Added optional ROCm operator pacing to the worker. Large BF16 Medium bass completed in 123.089 s on the guarded 4 s synthetic trial with benchmark cooling, 2,897,377,792 bytes allocated, 66°C peak GPU. The larger one-pass model remains costly.

CPU, CUDA and ROCm Compose configurations resolved. Built preview images with tag fission-v1. Backed up preview DB and media and captured hashes. Deployed on 18572, preserving DeFormer and BS FP16 and advertising BF16 and FP32 for Stem Fission. Stopped the preview worker after 1/2 Small windows. On restart confirmed interrupted 50%, waiting job, manual pause, in order. No dispatch before explicit queue activation.

## Crash continuation and network boundaries

The recovered Small job finished 32.8 s after manual activation. Its static bass follower completed in 3.44 s with 33.9 MB peak device allocation, no inference windows. WAV static and dynamic export both matched bass exactly. Two uninterrupted real Small BF16 passes (58.46 and 49.51 s with benchmark cooling) matched recovered 352800-frame stereo WAV samples in all four stems bit for bit. Removed only the synthetic track and its jobs.

The 123 s selective Large trial justified a finer stopping point for multi-network windows. Store completed FP32 network estimates in checksummed job-private temporary files, then use the usual SQLite window commit. Mocked interruption, resume, corruption and three-pass order checks passed. Django checks and migration consistency passed. The CPU audio run passed 87 of 90 tests with three optional skips. All six process-exit publication fault cases and concurrent action tests passed.

## Release checks and benchmarks

Django checks and dry-run migration consistency passed. The full isolated worker suite passed 90/90 with all optional audio, DeFormer, ZFTurbo and HIP tests enabled. Added exact transfer resume and offline staged-file recovery tests, stride/pass/precision cache separation, and stronger checksums for intermediate Large estimates. Frontend queue and Fission checks, changed-file ESLint, TypeScript with useUnknownInCatchVariables disabled and production Webpack passed. Strict standalone TypeScript hits the existing dependency error in react-dropzone-uploader/dist/Dropzone.tsx line 504. The CPU build imported its isolated Torch and TorchAudio 2.11.0 wheels. CUDA was configuration-checked only.

All three released variants completed guarded, offline BF16 trials on gfx1103. Dereverb Highest took 132.36 s on the eight-second recovered vocal. Reverb equaled input minus dry vocals exactly. Both BS modes and both Demucs variants finished the comparison. See docs/performance-results.md for the protocol and limitations. Keep raw logs, thermal samples, the preview backup and test signals outside Git.

The matched four-second Small trial took 32.23 s in BF16, 37.87 s in FP16 and 85.74 s in FP32. FP16 gave a closer numerical match to FP32 on this fixture but no speed or allocation benefit over BF16. Retain the upstream BF16 default where supported. Built isolated fission-v2 images and verified the preview queue was empty before replacement.

## Final preview and validation

The updated precision preview is online. All three variants report BF16 and FP32. Existing model precision defaults are unchanged. The queue is empty, the SQLite integrity check passed, counts remained 1 source, 3 dynamic results and no other mixes or jobs. Original media hashes match. Production was left alone.

Large High BF16 completed all three passes on the same four-second bass request in 355.81 s with external cooling delays and 69°C peak GPU edge. A separate mocked Large partial-cache test measured five commit boundaries at 6.55 ms median and restored the first window in 5.99 ms. No matched music multitracks, full-length Large run, real multi-instrument crash test, physical reboot or NVIDIA validation. Future overlap work should preserve algorithm 1 for existing jobs and add validated numeric plans with a distinct version where semantics change.
