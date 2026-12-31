# Final polish progress

Updated: 2026-12-31

## Environment

- Branch: `feature/final-polish`
- Worktree: `.worktrees/final-polish`
- Base verified: `eda59ae629efd64fe41bffc8ac665cf91a3a331d`
- Live remote branch check matched the validated commit at start.
- Preview project: `spleeter-final-polish`; dedicated storage under
  `.worktrees/perfdata/final-polish/`; loopback ports `127.0.0.1:18582/18583`;
  helper port `18766`.

## Milestone 1 — Persistent queue reordering

- [x] Model rank/revision migration with populated-data backfill (`0018_queue_reorder`)
- [x] Transactional reorder API with stale-revision conflict snapshot
- [x] Reservation/claim use the same rank order and invalidate stale dispatches
- [x] Queue UI drag handle, labeled Move up/Move down, focus and announcements
- [x] Backend/frontend tests and race verification
- [x] Isolated preview restart persistence verification
- [x] Commit `60ecb88`

Validation:
- `manage.py check` and `makemigrations --check --dry-run`: pass (only existing staticfiles/assets warning).
- `manage.py test api.test_render_queue api.test_queue_reorder api.test_stem_migration`: 19 tests pass.
- `python3.11 -m scripts.test_queue_reorder_races`: pass with separate SQLite connections.
- `node test-render-queue.js`: pass.
- `npm run build`: pass.
- Preview: paused queue, submitted three jobs, reversed order, stale revision
  returned `409` with current snapshot, restarted `api`/`celery-slow`, verified
  `paused=true`, `online=true`, preserved order and no automatic processing;
  cancelled jobs and manually resumed with the current generation.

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
- Preview: completed static DeFormer result recorded timing
  `elapsed_ms: 111500`, `stage: completed`, `eta_state: complete`,
  `progress_fraction: 1.0` in queue history.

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
- Preview: submitted synthetic tone via `POST /api/batch/items/` with static
  shared config; replay with the same idempotency key returned `replayed: true`
  and the original mix/job.
- `docs/batch-upload.md` documents the API, idempotency, rollback/cleanup and UI flow.

## Milestone 4 — Automatic stem loading

- [x] Automatic playback session keyed by mix and stem set (`Mixer/playback.ts`, `MixerPlayer.tsx`)
- [x] Synchronized scheduling, seeking, buffering and disposal (range-backed HTML media elements, shared clock, drift nudges/hard resync, buffering pause/resume)
- [x] Synthetic impulse alignment tests including 12 stems (`frontend/test-playback.js`)
- [x] Remove manual Load all stems path after validation
- [x] Commit `41e13fc`

Validation:
- `node test-render-queue.js`, `node test-batch-upload.js`, `node test-playback.js`: pass (using the frontend image with `--entrypoint sh`).
- `npm run build`: pass.
- Fixed the duplicate `runningMarkup` test variable that prevented the render-queue test from parsing when run directly.
- Preview: completed DeFormer dynamic result
  `2ac8de52-f080-4b04-98af-c3068e88d24c` served stem media with HTTP
  `Range: bytes=0-999` returning `206 Partial Content`; built assets include
  buffering/automatic playback markup.
- `docs/automatic-stem-playback.md` documents streaming, alignment, buffering and disposal behavior.

## Milestone 5 — Secure local file explorer integration

- [x] Folder eligibility endpoint and local mapping (`api/local_folder.py`, `GET /api/local-folder/`, `GET /api/local-folder/<kind>/<id>/`)
- [x] Authenticated loopback helper with strict path/origin validation (`scripts/folder_helper.py`)
- [x] Compact folder action with Copy Folder Path fallback (`FolderAction.tsx`, completed mix rows and mixer)
- [x] Security and stub-opener tests (`api/test_local_folder.py`, `scripts/test_folder_helper.py`, `frontend/test-folder-action.js`)
- [x] Foreground desktop opener handling and regression test (`d530a63`)
- [x] Commits `4c39600`, `d530a63`

Validation:
- `manage.py check` and `makemigrations --check --dry-run`: pass (only existing staticfiles warning).
- `manage.py test api.test_local_folder api.test_batch api.test_timing api.test_render_queue api.test_queue_reorder`: 35 tests pass.
- `python3.11 -m unittest scripts.test_folder_helper scripts.test_quality_campaign`: 12 tests pass (including foreground opener).
- `node test-folder-action.js`, `node test-render-queue.js`, `node test-batch-upload.js`, `node test-playback.js` and `npm run build`: pass.
- Preview: helper status reports available; completed dynamic result
  `2ac8de52-f080-4b04-98af-c3068e88d24c` and static result
  `319553e2-dd4f-48a1-b39d-c963d1e88472` mapped to the host media path;
  queued/unpublished mix returned `409`; stub opener received exactly one
  validated absolute directory; unauthorized origin/token, malformed id and
  wrong kind were rejected; CORS preflight returned `204` with the exact origin;
  real `xdg-open` returned `200` and opened the disposable result directory in
  Dolphin (foreground Dolphin process handled after the 2-second probe).
- `docs/local-folder.md` documents opt-in configuration, helper security checks, fallback and tests.

## Milestone 6 — Regression validation and handoff

- [x] Full backend/frontend test suites and builds
- [x] Isolated preview end-to-end verification
- [x] Documentation and handoff
- [x] Push `feature/final-polish` to `origin` and verify SHA

Validation:
- `manage.py check` and `makemigrations --check --dry-run`: pass (only existing
  `/webapp/frontend/assets` staticfiles warning).
- `manage.py test api -v 1`: 124 tests pass, 38 skipped.
- `python3.11 -m unittest scripts.test_folder_helper scripts.test_quality_campaign`:
  12 tests pass.
- `python3.11 -m scripts.test_render_recovery` and
  `python3.11 -m scripts.test_queue_reorder_races`: pass.
- Frontend `test-render-queue.js`, `test-batch-upload.js`, `test-playback.js`,
  `test-folder-action.js` and production `npm run build`: pass.
- Preview task IDs and evidence are stored under
  `.worktrees/perfdata/final-polish/`; preview services remain on loopback.

## Limitations / follow-up

- Preview used CPU only; optional hardware-acceleration validation (GPU/CUDA/ROCm)
  was not run.
- Full manual browser GUI interaction was not automated; frontend behavior is
  covered by deterministic Node tests, the production build, and preview
  HTTP/media/helper integration checks.
- Local folder launch is implemented only for the opt-in Arch Linux desktop
  helper path; cloud/remote deployments hide the action.

## Independent review remediation

- [x] High — checkpoint/cache identity: exact timing-only adapter revisions are
  canonicalized to the validated base digests; non-matching files, changed
  weights and geometry still invalidate reuse. Added exact-revision, cache-hit
  and changed-weight regression tests in commit `1fa2205`.
- [x] High — abandoned render timing: coordinator recovery freezes only the
  durable elapsed high-water mark, cooperative finalization now happens under
  the queue lock, and API timing projections no longer extrapolate a possibly
  stale worker clock. Added abandoned-pool-loss, stale-read and reset-clock
  coverage in this change.
- [x] Medium — ETA scope: inferred rates now use checkpoint-committed work;
  intra-window refinement no longer contributes estimator samples. When
  evidence covers only the active stage, the UI labels the value “Current
  stage” and explicitly says the overall ETA is still calculating. Added
  loading-without-plan, partial-refinement and 100%-encoding regression tests.
  `api.test_timing` (9 tests) and the queue frontend test pass.
- [x] High — stem startup/CORS: stems remain muted until every play promise
  settles and the group is aligned; media uses anonymous CORS before assigning
  its source; seeking exactly to the end now stops cleanly. The delayed-start,
  CORS-mode, end-seek, buffering and 12-stem alignment frontend tests pass.
- [x] Medium — batch idempotency/rollback: keys bind to upload digest, mix kind
  and canonical settings; concurrent same-key requests serialize, retries keep
  the original settings, and storage cleanup owns the file before source INSERT.
  Backend batch tests (8) and frontend batch retry tests pass.
- [x] High — local-folder credentials and host paths: Django now returns only
  non-secret helper availability and media-relative eligibility metadata, with
  no-store headers. The helper pairs through a short-lived one-use console
  code, keeps its eight-hour session token in memory, and returns absolute paths
  only through its authenticated fallback endpoint. API, helper and frontend
  regression suites pass.
- [x] Medium — frontend TypeScript diagnostics: playback gain keys are narrowed
  to known stem IDs; the stage-only ETA state is represented in the model;
  history rows pass the required reorderable snapshot; and optional track
  access is guarded. `tsc --noEmit` and production build pass.
- [ ] High — real-browser media capture under cross-origin COEP was not
  automated. Deterministic playback tests cover delayed startup, CORS mode
  ordering, buffering, seek/end behavior and alignment; see
  `docs/automatic-stem-playback.md` for the validation boundary.
- The sandboxed headless Chromium async-page probe completed successfully.
  The folder-helper suite's 11 tests passed on rerun.
- [x] Full Django API suite: 135 tests pass, 40 skipped. The queue rank
  migration test now seeds the pre-migration queue row itself, avoiding
  dependence on prior `TransactionTestCase` data-migration state.
- [x] `manage.py check`, `makemigrations --check --dry-run`, frontend
  `tsc --noEmit`, four focused frontend test scripts, production build and
  `git diff --check` pass. The only Django system-check warning is the existing
  missing `/webapp/frontend/assets` directory.

Review-fix commits:
- `a16d2a2` — freeze abandoned render timing at durable samples.
- `07eacf7` — label partial render ETA evidence.
- `d344309` — bind batch retries to their original request.
- `c22b92a` — keep synchronized stems muted until aligned.
- `4ad382c` — pair folder helper without exposing host paths.
- `00dd3f3` — fix frontend timing and optional track types.
- `8668ef9` — make the queue migration test self-contained.
- `4422ff1` — guard batch storage cleanup until a storage key is allocated;
  bind filename to request identity.
- `ede8964` — accept exact `eda59ae` and `cc05a95` adapter identities while
  preserving weight and Fission evidence checks.
- `59b70e3` — share helper pairing tokens across result components in browser
  memory.
- `1012349` — fence asynchronous playback operations so stale starts/seeks
  cannot unmute or restart the monitor.
- `5ea4703` — provide per-file removal for failed batch rows without clearing
  successful submissions.
- `fb850fc` — exclude interrupted publishing phases from completed-duration
  ETA samples.
