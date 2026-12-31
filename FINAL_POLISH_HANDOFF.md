# Final polish handoff

Updated: 2026-12-31

## Current state

Implementation is on `feature/final-polish` in `.worktrees/final-polish`,
based on validated commit `eda59ae629efd64fe41bffc8ac665cf91a3a331d`.
No production deployment or upstream pull request has been touched.

Completed commits:
- `60ecb88` — Milestone 1: persistent queue reordering (rank/revision migration,
  transactional reorder API, worker claim/reservation order, accessible UI).
- `41159ac` — Milestone 2: active elapsed time, stage tracking and ETA.
  Timing is attempt-scoped and guarded; see `docs/render-timing.md`.
- Milestone 3 (current commit): batch upload/folder mode, durable per-item
  idempotency (`0020_batch_submission`), atomic rollback/cleanup, shared mix
  controls, sequential submission and retry summary; see `docs/batch-upload.md`.

## How to continue

1. Read `FINAL_POLISH_PLAN.md` and `FINAL_POLISH_PROGRESS.md`.
2. Continue with milestone 4 in the plan: automatic synchronized stem playback
   session keyed by mix/stem URLs, disposal, alignment tests including 12 stems,
   and removal of the manual Load all stems path after validation.
3. Preserve manual queue activation after recovery, pause reasons, existing
   separator/cache/checkpoint behavior and all unrelated code.
4. Finish with the fresh isolated preview, full regression suite and push only
   `feature/final-polish` to `origin`.

## Validation environment

- Backend image: `spleeter-local/backend:quality-v2` with the worktree mounted
  at `/webapp`; run `manage.py` commands via `docker run --rm --entrypoint
  python3.11`.
- Frontend image: `spleeter-local/frontend:quality-v2` mounting `frontend/src`,
  `frontend/test-render-queue.js` and `frontend/test-batch-upload.js`; run
  `node test-render-queue.js && node test-batch-upload.js && npm run build`.

## Known limitations / blockers

- None blocking. Optional hardware acceleration tests remain planned for the
  final isolated preview record.
