# Render queue implementation log

## Baseline

Created feature/persistent-render-queue from a5c4d98, fast-forwarded to 7dd41d6 (precision UI, migration 0015). Independent checkout. Existing master and integration Nginx edits untouched. Only the precision preview on loopback port 18572 is a deployment target. Never run the production library launcher.

Disposable offline CPU container passed Django check, migration consistency, 57 tests (19 optional skips). The existing Node 16 frontend image built the production bundle. The installed preview DeFormer inference file matches the inspected pinned source (SHA-256 1839de9bf862427d175b2c88853d9eaaec8729d169bf59d17fafb17dbee784d1).

Work order: durable state and startup fence, incremental checkpoints, inference and publication, frontend, fault tests and preview, guarded measurements, documentation and fork-only push. Never start previous unfinished work until explicit Resume Queue. Stop hardware trials at 88 C GPU edge, 92 C Tctl or under 4 GiB available memory. Earlier DeFormer runs exceeded this limit.

## Persistent state

Added migration 0016 and transactional queue controls. SQLite write-first locking, ordered claims and generation checks passed the disposable Django suite (61 tests, 19 skips), system check and migration consistency. Next wire the scheduler and HTTP controls.

## Worker and HTTP integration

The slow worker starts its coordinator before the consumer, and an isolated Celery prefork smoke run logged recovery before connection and readiness. Added the private volume, controls, transactionally gated dispatch, local publication and history. Legacy tasks only drain. Django checks and 62 tests passed (19 optional skips). Next add cooperative inference boundaries and the durable manifest.

## Incremental persistence

Implemented FP32 prefix and tail checkpoints. Four CPU tensor tests passed covering six interrupted publication points, no-space handling, corruption, compatibility, multiple restores, exact samples and normalization. Only the current batch writes its sample span. Startup validates committed files and cleans orphans. Next integrate the two real inference paths.

## Separation loops

Both inference adapters now restore unnormalized samples and weights with exact original window arithmetic. The CPU audio suite passed 66 checks (two HIP skips). The expanded six-check checkpoint suite passed, including two interruptions per real loop with exact sample equality for a small DeFormer network at 48 kHz and 0.3 overlap, and BS selective mocked forward with overlap factor three and batch two. Preserved precision, compilation, cache and selective decoding paths. Hardware tests pending.

## Interface and preview

Production Webpack passed, UI queue tests passed, changed-file ESLint had zero errors and four existing any warnings in Home. Strict tsc reports TS18046 in react-dropzone-uploader, tsc with --useUnknownInCatchVariables false passes. Private backup, launcher and logs in ../perfdata/render-queue. Offline migration rehearsal verified 1,045 referenced files and all 162 tracks and 164 dynamic mixes. Only spleeter-precision-preview was rebuilt on loopback 18572. Empty boot registered one execution slot. Next test active work, crash/recreation and guarded benchmarks.

## Crash recovery and hardware validation

Killed only the isolated preview slow container after BS six-stem batch 1/2. Forced recreation and then complete stack stop/start both restored 50% interrupted, one manual pause and one queued, in order. Chromium rendered the recovered warning without starting anything. Explicit activation completed the dynamic job in 12.44 s, leaving individual pauses intact. A subsequent selective static vocals render completed and the cancelled row stayed in history. Added independent process exit fault injection (all six stages passed) and 16-way duplicate claim and action races. Found and fixed a pending-token capacity race when an earlier job resumes. Lightweight suite now 72 checks (25 optional skips).

Radeon 780M BS six-stem FP16, 8 s synthetic stereo, 2 segments. Reference 6.357 s, checkpointed 6.067 s including 54.735 ms writes. Committed storage 18,345,600 bytes at pause and 22,048,000 bytes after final batch. Fresh interpreter resume loaded in 1.686 s, remaining inference and reconstruction 3.795 s. All channels of every stem bit-identical, lag zero, peak, relative, RMS, spectral and boundary errors zero. Timings are single trials. See private rq-780-bs1 logs. Two DeFormer-S attempts with different benchmark-only cooling strategies stopped at 89 C GPU edge. Do not retry on this host. No completed full-checkpoint DeFormer performance or quality claim.

## Preview controls and validation hardening

The real 5-stem BS preview took 3.47 s from Pause to Paused (manual). Device-wide GTT usage fell from 2,574 to 305 MiB, including unrelated system use. A second eligible render ran and a graceful slow-worker stop after its first batch took 5.58 s. Both reached 2/2 committed. On restart Resume Queue completed just the interrupted render in 7.77 s. The manual one waited until its own Resume and finished in 8.19 s. The rebuilt preview also paused a 4-stem static job globally in 3.27 s. Individual Resume queued it without running. Global activation completed it.

Added an activation gate during file validation, device lock through child exit, fallback to the preceding verified batch on isolated file loss, output stream and immutable metadata checks, and stricter legacy geometry matching. Initial tests caught an in-memory manifest alias and a misplaced test assertion. Both were corrected. Of 80 tests, all 80 passed in the guarded ROCm image, 78 passed with two HIP skips on CPU, and 51 passed with 29 optional skips in the lightweight run. Django check and migration consistency passed. All six process-exit tests and concurrent actions passed again. Production Webpack, UI tests, changed-file ESLint (four existing warnings), TypeScript with relaxed catch variables, and Compose CPU, GPU and preview config checks passed. The first pushed revision passed GitHub Actions run 52761240466.

Deleted only the synthetic test track and its own six preview jobs via the API. DB integrity OK, original preview counts unchanged, no remaining jobs, checkpoint records or FP32 checkpoint files. The isolated preview is online. Production was never a target.

## Delivery

The [operator guide](docs/render-queue.md) covers controls, compatibility, format, storage, measurements, deployment and rollback. Internal links and both shell examples passed syntax checks. The independent checkout includes integration/deformer-rocm at 7dd41d6 and the preview reports migrations 0014, 0015 and 0016 applied. The isolated launcher is `../perfdata/render-queue/preview` relative to the feature checkout. Use that launcher for this preview, since the previous precision launcher points to images from before the migration. Keep the private baseline and logs outside Git. Do not copy the upgraded DB into an older installation.

Remaining optional evidence needs cooler hardware for a full-weight DeFormer-S comparison. Use the same input and settings for reference, continuous, pause and resume. Stop at the existing guard thresholds. No real power cut or operating-system reboot was performed. Recheck the latest branch push on the fork's Backend regression tests workflow and keep production separate.
