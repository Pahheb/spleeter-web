# Final polish progress

Base verified locally at eda59ae629efd64fe41bffc8ac665cf91a3a331d. Created the isolated rebuild worktree. The original final-polish branch was left intact.

## Queue ordering

Added a nullable rank override. Existing rows and new submissions use their original sequence until moved. Reorder, claim, and cancellation share the existing write gate. Worker startup preserves rank and still requires explicit queue activation for unfinished work.

Verified 12 queue tests, six crash recovery boundaries, concurrent reorder/claim/cancel, frontend queue tests, TypeScript, Django check and migration consistency in disposable offline containers.

## Elapsed time and ETA

Persist attempt-scoped monotonic samples at checkpoints, safe stops, successful publication, and every five seconds during long stages. Recovery retains the last committed sample. ETA combines smoothed committed-window costs with observed comparable finalization costs. Cache-only or unmeasured plans show unavailable when there is no reliable total. Numerical adapters and cache keys are untouched.

Passed the 104-test backend suite (3 optional skips), 16 focused timing/queue tests, the recovery/race script, and an isolated upgrade that resumed a baseline-written checkpoint and read a baseline-written native cache entry. Frontend queue tests, TypeScript, and production build passed.

## Batch submission

Added multi-select, drop and folder input with ordered per-file submission. A durable receipt binds file bytes, filename, mix type and options. Failed validation rolls back only that item. Storage cleanup is limited to the exact newly allocated object. An ambiguous retry keeps the original request and key.

Passed 15 batch and queue backend tests, migration consistency, frontend batch and queue tests, and TypeScript in disposable containers.

## Automatic stems

Enabled the existing sequential Tone.js loading path for 12 stems and removed the separate bulk-load button. The player waits for the automatic pass before starting playback and retains per-stem retry/unload, download and export.

Frontend regression verifies one request per stem, sequential decoding, a shared transport start and disposal. In the isolated preview, Chromium fetched each of 12 stems exactly once. Synthetic impulses aligned at 0.25 seconds, and all 12 sources used the same scheduled start and offset both initially and after seeking to 4 seconds. The 4-stem result also auto-loaded. TypeScript and production build passed.

## Local folder action

Added an optional desktop-user bridge on IPv4 loopback. The app supplies only separation-relative metadata for completed local files. The bridge checks app origin, Host and session token, walks trusted directories without following symlinks, and opens the exact verified result with one fixed xdg-open argument.

Passed four backend folder tests and frontend stale-session coverage. In the isolated preview, Chromium paired with the real bridge, opened the exact synthetic result in Dolphin, and showed the exact path when clipboard permission was denied. A browser batch skipped an unsupported file, continued past malformed audio, and queued both valid files in order with the queue paused. The up button persisted the new order.

## Final regression

Django checks and migration consistency passed. The full backend suite ran 112 tests with 3 optional skips. Queue races, all six crash boundaries, baseline checkpoint and native-cache reuse, and two quality-campaign tests passed. Frontend regressions, TypeScript, and the production build passed. No heavy GPU benchmarks were run.

Final cleanup combined elapsed and progress persistence into one checkpoint row update. The full backend suite, crash and race script, baseline artifact upgrade, and quality campaign tests passed again.
