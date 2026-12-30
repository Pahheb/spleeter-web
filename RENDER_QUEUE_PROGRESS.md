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
