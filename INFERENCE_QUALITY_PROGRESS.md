# Inference quality progress

## Baseline

Feature branch from 92a7692. Target only spleeter-precision-preview (fission-v2, loopback 18572). No production deployment. Keep private trial records outside Git in ../perfdata/quality.

The preview uses a 176400-sample DeFormer context, BS 563200 samples with divisor 2, Demucs 25% with zero shifts, and the original eight-second Fission presets including Dereverb. No authorized matched musical stems identified. Keep new overlap candidates private until validated. Guard active trials at 12 hours total, abort at 88 C GPU edge, 92 C Tctl or below 4 GiB available memory. Earlier heavy DeFormer trials hit thermal limits.

Next implement versioned requests, schedules, continuation, UI and guarded comparisons. Require independent musical evidence, listening review, at least 20% shorter renders and at most 0.2 dB median loss in both SDR metrics per active stem before changing defaults.

## Frozen requests and public API

Added per-checkpoint capability lists, normalized preset aliases, public validation, a version 2 numeric plan and worker precision snapshot. Retained version 1 dispatch and existing serialized mix identities. Forty targeted tests passed in the offline worker. No schema change.

## Overlap schedules

All eight fractional candidates passed mocked DeFormer upstream parity and BS identity checks across partial, short and exact boundaries. BS uses a separate stride for numeric requests, disabling the fade for zero overlap. Legacy divisor scheduling remains available. Exact default adapter digest bridge only. Additional interruption cycles initially exposed a stale test attempt UUID, corrected by reloading the claim. All 39 targeted tests passed.

## Stem Fission

Added per-pass Large continuation using complete FP32 target and complement state, job-bound checksums and atomic replacement. V1 jobs retain network-level recovery. Verified interruption after pass one and two against the pinned official forward, including corruption detection. All 16 targeted tests passed, including residual and partial cache recovery.

## Demucs v4

V2 Demucs jobs now persist a seed, explicit shift offsets per ensemble member and a schedule of adjacent sample ranges. Restore only one stream in RAM at a time. Native cache identities include loaded state tensors, package code and the complete schedule. V1 Demucs jobs retain restart behavior. Compared 32 mock bag combinations with installed apply_model and restored across shift and member transitions. All 36 targeted tests passed.

## Hardware qualification

The read-only DeFormer weight mount initially prevented the upstream lock. A private disposable symlink directory resolved it. A single paced S FP16 four-second synthetic probe then jumped from 70 to 90 C in 200 ms and was aborted by the external guard. No usable timing. Do not retry heavy DeFormer on this laptop. Tightened the guard to 78 C edge with 50 ms sampling for remaining GPU checks. No system configuration changes.

## Interface

The shared static and dynamic form maps slider indices to capability values, restores valid defaults, exposes discrete Demucs shifts and separate Large passes, and keeps vocal input on reset. React controls and legacy preset fallback tests, changed-file ESLint and TypeScript with the existing relaxed catch flag passed in the Node 16 preview image.

## Benchmark tools and worker validation

Added manifest-driven matched campaigns, private prediction checksums, scoring on interior samples, paired deltas, bootstrap intervals and Pareto summaries. Added benchmark-only BS augmentation, fractional overlap and Large two-pass switches. The worker now probes actual FP16 capability in a short-lived child because ROCM_ARCH is a build argument in the slow image.

All 99 worker tests passed with optional HIP, DeFormer, LowMem and Fission checks enabled. Django check and dry-run migration consistency passed. All six process-exit boundaries and concurrent claim, pause, resume and cancel checks passed. Built separate quality-v1 images from the existing preview runtime.

Paced 16 s BS six-stem FP16 synthetic comparisons finished at 50%, 25% and 37.5%. Warm times were 50.968, 30.615 and 40.656 s respectively. No aligned musical truth. The synthetic guitar output changed substantially at 25%. Retain 50% and keep candidates private. Detailed measurements in the report. Raw outputs and guard traces remain under ../perfdata/quality.

## Real Demucs recovery correction

The first guarded real CPU v4 comparison disagreed with upstream by 0.007167 peak. The sinusoidal transformer draws a Python random position once per segment even for a zero-length shift range. Added those draws to the schedule and regression model. Real four-second v4 with two shifts and Fine-tuned with one shift across four members now match the seeded official output bit for bit after an interruption, coordinator restart and manual activation. Cache reads matched exactly. Rebuild as quality-v2 before preview validation.

## Guarded trials and preview verification

Added optional local sensor checks, a cumulative 12-hour output-directory budget and private runner checks. Both offline runner tests passed. Completed the guarded 50% Large two-pass BF16 synthetic bass request in 245.041 s with 2766 MiB peak GPU allocation and 74 C peak edge. This remains a private benchmark. No more trials on this hardware for this campaign.

Built and started the isolated quality-v2 preview after saving the matching offline volume backup in ../perfdata/quality/preview-before.tar. Both forms passed live Chromium checks. After restarting the worker, three queued test jobs stayed inactive, in order, with the individual pause intact. Removed the disposable test data. All 13 original preview media checksums matched. No production changes.

## Release candidate

The preview API returned the expected public capability matrix and SQLite integrity_check returned ok. See docs/inference-quality.md for control, deployment and rollback instructions and docs/inference-quality-results.md for the measurements, manifest and remaining gates. No default changes. Awaiting authorized aligned musical stems, independent listening review and a thermally suitable platform for heavy trials. Keep the unvalidated overlap, two-pass and BS augmentation choices private.
