# Final polish plan execution record

Approved plan: `Thread A — Final spleeter-web usability improvements` in the main checkout.
Base: `eda59ae629efd64fe41bffc8ac665cf91a3a331d` (`feature/inference-quality-controls`),
validated against `origin` on 2026-12-31.
Worktree: `.worktrees/final-polish`, branch `feature/final-polish`.
Publishing target: personal fork `origin` (`https://github.com/Pahheb/spleeter-web.git`),
only `feature/final-polish`, no upstream pull request and no production deployment.

## Milestones and commits

| Milestone | Status | Commit |
| --- | --- | --- |
| 1. Persistent queue reordering | Done | `60ecb88` |
| 2. Active elapsed time and ETA | Done | `41159ac` |
| 3. Batch song and folder submission | Done | `8788ccf` |
| 4. Automatic stem loading | Done | `41e13fc` |
| 5. Secure local file explorer integration | Done | `4c39600`, follow-up `d530a63` |
| 6. Regression validation and handoff | Done | final documentation commit |

## Architecture decisions as implemented

- Additive migrations only: queue rank/revision, timing metadata, batch idempotency,
  and folder-helper eligibility are applied in the isolated preview.
- Existing separator implementations, native caches, checkpoints, and manual
  queue activation after recovery remain unchanged unless a milestone requires
  additive hooks.
- Queue ordering uses an explicit `RenderJob.rank`, backfilled from `sequence`;
  `sequence` remains the immutable submission identifier and public row number.
- Timing uses attempt-scoped monotonic high-water samples guarded by attempt and
  status, with stage/estimator-specific ETA evidence.
- Batch idempotency is a durable per-item record; source/mix/job writes roll back
  together and failed uploads are cleaned up.
- Automatic playback uses one session keyed by mix and stems, with range-backed
  media elements, buffering coordination, drift correction and disposal.
- Local folder access is opt-in and environment-configured; cloud storage,
  unpublished results, legacy root-level outputs, disagreeing folders and
  symlinks are ineligible. The loopback helper validates origin, token and paths
  and opens one validated absolute directory.
- Each feature was validated independently before its commit.

## Preview setup

The preview uses a fresh Compose project (`spleeter-final-polish`), fresh image
tag (`final-polish-4c39600`), loopback ports (`127.0.0.1:18582/18583`, helper
`18766`), and dedicated SQLite, Redis, media and checkpoint storage under
`.worktrees/perfdata/final-polish/`. Production and earlier quality previews are
not reused or modified. Runtime containers were built from `4c39600`; the host
helper was exercised from the final working tree (content committed in
`d530a63`).

## Validation summary

- `manage.py check` and `manage.py makemigrations --check --dry-run`: pass,
  with only the existing missing `/webapp/frontend/assets` staticfiles warning.
- `manage.py test api -v 1`: 124 tests pass, 38 skipped.
- `python3.11 -m unittest scripts.test_folder_helper scripts.test_quality_campaign`:
  12 tests pass.
- `python3.11 -m scripts.test_render_recovery` and
  `python3.11 -m scripts.test_queue_reorder_races`: pass.
- Frontend `test-render-queue.js`, `test-batch-upload.js`, `test-playback.js`,
  `test-folder-action.js` and production `npm run build`: pass.
- Isolated preview verified completed DeFormer dynamic/static results, active
  timing/ETA completion, queue reorder/pause/stale conflict/restart/manual-resume
  persistence, batch replay/rollback behavior, unpublished eligibility rejection,
  local host mapping, helper exact stub argv and security rejections, real
  `xdg-open` launch in Dolphin, media byte-range streaming and built UI assets.
- Optional hardware-acceleration tests were not run in the CPU preview; no full
  automated browser GUI interaction was performed.
