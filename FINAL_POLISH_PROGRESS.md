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
