# Final polish progress

Updated: 2026-12-31

## Environment

- Branch: `feature/final-polish`
- Worktree: `.worktrees/final-polish`
- Base verified: `eda59ae629efd64fe41bffc8ac665cf91a3a331d`
- Live remote branch check matched the validated commit at start.

## Milestone 1 — Persistent queue reordering

- [x] Model rank/revision migration with populated-data backfill (`0018_queue_reorder`)
- [x] Transactional reorder API with stale-revision conflict snapshot
- [x] Reservation/claim use the same rank order and invalidate stale dispatches
- [x] Queue UI drag handle, labeled Move up/Move down, focus and announcements
- [x] Backend/frontend tests and race verification
- [ ] Isolated preview restart persistence verification (deferred to final isolated preview)
- [x] Commit `60ecb88`

Validation:
- `manage.py check` and `makemigrations --check --dry-run`: pass (only existing staticfiles/assets warning).
- `manage.py test api.test_render_queue api.test_queue_reorder api.test_stem_migration`: 19 tests pass.
- `python3.11 -m scripts.test_queue_reorder_races`: pass with separate SQLite connections.
- `node test-render-queue.js`: pass.
- `npm run build`: pass.

## Milestone 2 — Active elapsed time and ETA

- [x] Attempt-scoped monotonic high-water timing persistence (`0019_render_timing`, `api/timing.py`)
- [x] Stage and progress estimator for all separator families (DeFormer/BS exact windows, Fission windows + refinement/network milestones + partial/full cache hits, Demucs actual member/shift/segment schedule)
- [x] Cooperative pause final interval, fixed paused time, hard-loss last-sample recovery, restart reset
- [x] Queue, mix table and mixer ETA display via shared `RenderControls`; timing-only changes skip library refresh
- [x] Deterministic clock/estimator tests (`api/test_timing.py`, frontend test)
- [x] Commit `41159ac`

Validation:
- `manage.py check`, `makemigrations --check --dry-run`: pass.
- `manage.py test api.test_timing api.test_render_queue api.test_queue_reorder`: 22 tests pass.
- `python3.11 -m scripts.test_render_recovery`: pass.
- `node test-render-queue.js` and `npm run build`: pass.

## Milestone 3 — Batch song and folder submission

- [x] Durable per-item idempotency model/endpoint with rollback and cleanup (`0020_batch_submission`, `BatchSubmissionView`)
- [x] Deterministic multi-file/folder picker and shared mix controls (`BatchUpload`, shared `SeparatorFormGroup`/`FissionForm`)
- [x] Sequential submit, summary and retry failures
- [x] Tests (`api/test_batch.py`, `frontend/test-batch-upload.js`, FissionForm batch case)
- [x] Commit `8788ccf`

Validation:
- `manage.py check` and `makemigrations --check --dry-run`: pass.
- `manage.py test api.test_batch api.test_timing api.test_render_queue api.test_queue_reorder`: 27 tests pass.
- `node test-render-queue.js`, `node test-batch-upload.js` and `npm run build`: pass.
- `docs/batch-upload.md` documents the API, idempotency, rollback/cleanup and UI flow.

## Milestone 4 — Automatic stem loading

- [x] Automatic playback session keyed by mix and stem set (`Mixer/playback.ts`, `MixerPlayer.tsx`)
- [x] Synchronized scheduling, seeking, buffering and disposal (range-backed HTML media elements, shared clock, drift nudges/hard resync, buffering pause/resume)
- [x] Synthetic impulse alignment tests including 12 stems (`frontend/test-playback.js`)
- [x] Remove manual Load all stems path after validation
- [x] Commit

Validation:
- `node test-render-queue.js`, `node test-batch-upload.js`, `node test-playback.js`: pass (using the frontend image with `--entrypoint sh`).
- `npm run build`: pass.
- Fixed the duplicate `runningMarkup` test variable that prevented the render-queue test from parsing when run directly.
- `docs/automatic-stem-playback.md` documents streaming, alignment, buffering and disposal behavior.

## Milestone 5 — Secure local file explorer integration

- [x] Folder eligibility endpoint and local mapping (`api/local_folder.py`, `GET /api/local-folder/`, `GET /api/local-folder/<kind>/<id>/`)
- [x] Authenticated loopback helper with strict path/origin validation (`scripts/folder_helper.py`)
- [x] Compact folder action with Copy Folder Path fallback (`FolderAction.tsx`, completed mix rows and mixer)
- [x] Security and stub-opener tests (`api/test_local_folder.py`, `scripts/test_folder_helper.py`, `frontend/test-folder-action.js`)
- [x] Commit

Validation:
- `manage.py check` and `makemigrations --check --dry-run`: pass (only existing staticfiles warning).
- `manage.py test api.test_local_folder api.test_batch api.test_timing api.test_render_queue api.test_queue_reorder`: 35 tests pass.
- `python3.11 -m unittest scripts.test_folder_helper scripts.test_quality_campaign`: 11 tests pass.
- `node test-folder-action.js`, `node test-render-queue.js`, `node test-batch-upload.js`, `node test-playback.js` and `npm run build`: pass.
- `docs/local-folder.md` documents opt-in configuration, helper security checks, fallback and tests.

## Milestone 6 — Regression validation and handoff

- [ ] Full backend/frontend test suites and builds
- [ ] Isolated preview end-to-end verification
- [ ] Documentation and handoff
- [ ] Push `feature/final-polish` to `origin` and verify SHA
