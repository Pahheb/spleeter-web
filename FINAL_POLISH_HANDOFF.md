# Final polish handoff

Updated: 2026-12-31

## Current state

Implementation is on `feature/final-polish` in `.worktrees/final-polish`,
based on validated commit `eda59ae629efd64fe41bffc8ac665cf91a3a331d`.
No production deployment or upstream pull request has been touched.

Completed commits:
- `60ecb88` — Milestone 1: persistent queue reordering (rank/revision migration,
  transactional reorder API, worker claim/reservation order, accessible UI).
- Milestone 2 (next commit) — active elapsed time, stage tracking and ETA.
  Timing is attempt-scoped and guarded; see `docs/render-timing.md`.

## How to continue

1. Read `FINAL_POLISH_PLAN.md` and `FINAL_POLISH_PROGRESS.md`.
2. Continue with milestone 3 in the plan: batch upload/submission with durable
   per-item idempotency, deterministic selection order, shared controls,
   rollback/cleanup and retry failures.
3. Preserve manual queue activation after recovery, pause reasons, existing
   separator/cache/checkpoint behavior and all unrelated code.
4. Finish with the fresh isolated preview, full regression suite and push only
   `feature/final-polish` to `origin`.

## Validation environment

- Backend image: `spleeter-local/backend:quality-v2` with the worktree mounted
  at `/webapp`; run `manage.py` commands via `docker run --rm --entrypoint
  python3.11`.
- Frontend image: `spleeter-local/frontend:quality-v2` mounting `frontend/src`
  and `frontend/test-render-queue.js`; run `node test-render-queue.js && npm run
  build`.

## Known limitations / blockers

- None blocking. Optional hardware acceleration tests remain planned for the
  final isolated preview record.
