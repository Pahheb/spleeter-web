# Final polish handoff

Updated: 2026-12-31

## Current state

Implementation is on `feature/final-polish` in `.worktrees/final-polish`,
based on validated commit `eda59ae629efd64fe41bffc8ac665cf91a3a331d`.
No production deployment or upstream pull request has been touched. The
working tree is clean and the branch is pushed to personal fork `origin`
(`https://github.com/Pahheb/spleeter-web.git`); no other branch was pushed.

Completed feature commits:
- `60ecb88` — Milestone 1: persistent queue reordering (rank/revision migration,
  transactional reorder API with stale conflict snapshot, worker claim/reservation
  order, accessible queue UI, authored reorder race tests).
- `41159ac` — Milestone 2: active elapsed time, stage tracking and ETA
  (attempt-scoped monotonic high-water timing, guarded updates, estimator support
  for DeFormer/BS-RoFormer/Fission/Demucs, shared UI ETA display); see
  `docs/render-timing.md`.
- `8788ccf` — Milestone 3: batch upload/folder mode, durable per-item
  idempotency (`0020_batch_submission`), atomic rollback/cleanup, shared mix
  controls, sequential submission and retry summary; see `docs/batch-upload.md`.
- `41e13fc` — Milestone 4: automatic synchronized stem playback session keyed
  by mix/stem URLs, range-backed streaming media with bounded buffering,
  seek/buffering group handling, disposal and 12-stem impulse alignment tests;
  removed the manual Load all stems UI; see `docs/automatic-stem-playback.md`.
- `4c39600` — Milestone 5: local folder eligibility endpoint, opt-in
  authenticated loopback helper with strict origin/path/symlink checks, compact
  folder action with Copy Folder Path fallback and stub-opener/security tests;
  see `docs/local-folder.md`.
- `d530a63` — Follow-up: treat a foreground desktop opener such as Dolphin as
  launched after the short probe interval, add regression coverage and document
  the behavior.
- Final documentation commit — this plan/progress/handoff update.
- `a16d2a2` — High: freeze abandoned render timing at durable samples.
- `07eacf7` — Medium: label partial render ETA evidence.
- `d344309` — Medium: bind batch retries to their original request.
- `c22b92a` — High: keep synchronized stems muted until aligned; set anonymous
  CORS before media source assignment and stop cleanly at exact end seeks.
- `4ad382c` — High: replace API-exposed folder credentials/paths with
  one-time helper pairing and authenticated path fallback.
- `00dd3f3` — Medium: resolve frontend TypeScript diagnostics.
- `8668ef9` — Make the queue migration regression test self-contained after
  full-suite `TransactionTestCase` flushing.
- `4422ff1` — Prevent failed batch storage writes and database rollbacks from
  deleting an existing same-named upload; include effective filename in replay
  identity.
- `ede8964` — Normalize exact `eda59ae` and `cc05a95` adapter identities while
  preserving changed-weight and Fission pass evidence.
- `59b70e3` — Share a paired helper bearer token across table and mixer result
  components.
- `1012349` — Fence pending stem play, seek and resume operations so stale
  promises cannot unmute or start the monitor.
- `5ea4703` — Add per-file removal for failed batch items and preserve successful
  rows and idempotency keys.
- `fb850fc` — Do not count interrupted publishing phases as completed ETA
  duration samples.

## Validation completed

- Backend: `manage.py check` pass (expected existing staticfiles warning for
  missing `/webapp/frontend/assets`); `makemigrations --check --dry-run` no
  changes; `manage.py test api -v 1` = 135 tests pass, 40 skipped.
- Backend scripts: `scripts.test_folder_helper` + `scripts.test_quality_campaign`
  = 12 tests pass; `scripts.test_render_recovery` pass;
  `scripts.test_queue_reorder_races` pass with separate SQLite connections.
  The helper suite's 11 tests passed on rerun.
- Frontend: `node test-render-queue.js`, `node test-batch-upload.js`,
  `node test-playback.js`, `node test-folder-action.js`, TypeScript
  `--noEmit` and `npm run build` pass in `spleeter-local/frontend:quality-v2`
  with `--entrypoint sh`.
- Isolated preview: project `spleeter-final-polish`, tag `final-polish-4c39600`,
  dedicated storage under `.worktrees/perfdata/final-polish/`, loopback ports
  `127.0.0.1:18582/18583`, helper port `18766`, DeFormer `s` model copied.
  Verified:
  - completed DeFormer dynamic result `2ac8de52-f080-4b04-98af-c3068e88d24c`
    and static result `319553e2-dd4f-48a1-b39d-c963d1e88472` (111.5s timing
    complete);
  - queue pause/reorder/stale `409`/API+worker restart/order preservation/manual
    resume and no automatic activation;
  - batch idempotency replay, unpublished eligibility `409`, completed local host
    path mapping;
  - helper exact single-absolute-argv stub opening, unauthorized origin/token,
    malformed id, traversal/symlink tests, CORS preflight `204`, and actual
    `xdg-open` launch of a disposable result in Arch KDE Dolphin;
  - nginx media `Range` returned `206 Partial Content`; built assets contain
    automatic playback/loading and folder action UI strings.

## Known limitations / blockers

- None blocking.
- Preview was CPU only; optional hardware-acceleration validation was not run.
- Full manual browser GUI interaction was not automated; deterministic frontend
  tests, production build, and preview HTTP/media/helper integration checks
  cover the behavior.
- A sandboxed headless Chromium async-page probe completed successfully.
  Real browser audio capture and cross-origin COEP validation remain unrun.
- Preview containers remain running for inspection at loopback ports
  `18582/18583` with helper data under the dedicated preview root. Stop only
  the `spleeter-final-polish` Compose project when no longer needed.

## Independent review follow-up

The review-confirmed checkpoint identity regression is fixed in commit
`1fa2205`, with compatibility limited to the exact timing-only adapter hashes
and tests for changed weights. Abandoned render time now freezes at the last
durable sample, cooperative completion is finalized while holding the queue
lock, and stale API reads do not extrapolate an unverified monotonic anchor;
the targeted timing/queue suite passes (16 tests).

ETA estimates now use committed inference checkpoints. If remaining work beyond
the current stage has no measured cost, the interface labels the displayed
number as a current-stage estimate rather than a total render ETA. Loading with
no inference plan, uncommitted refinement and 100%-encoding-with-unmeasured
publication are covered by regression tests; `api.test_timing` (9 tests) and
the queue frontend test pass.

Stem playback now stays muted until all play promises settle and the group is
aligned, sets anonymous CORS before media source assignment for COEP pages, and
stops on an exact seek-to-end. The deterministic playback suite covers delayed
startup, cross-origin mode configuration, end seek, forced buffering, and
12-stem impulse alignment.

Batch idempotency now rejects key reuse with different audio/settings, serializes
concurrent identical submissions, preserves request settings across ambiguous
retries, and removes a stored upload when the source INSERT fails. Backend batch
tests (8) and frontend batch retry tests pass. Migration `0021` adds the request
fingerprint; older records receive an empty fingerprint and mismatched replays
are rejected rather than being accepted without verifiable request identity.

The local-folder API now returns only non-secret helper availability and
media-relative eligibility metadata, with `Cache-Control: no-store`; it never
returns a helper credential or absolute host path. The desktop helper prints a
single-use 120-second pairing code, keeps the eight-hour token in memory, and
returns an absolute path only through its authenticated `/path` endpoint for
the copy fallback. API (9), helper (11), and frontend folder-action tests pass.
The three outstanding frontend type errors are fixed, and `tsc --noEmit`
passes.

The deterministic playback suite does not perform real browser audio capture
or exercise a cross-origin COEP deployment. That validation remains a
deployment-specific follow-up; the CORS mode ordering and delayed synchronized
startup are covered by the playback regression tests.

## Validation environment

- Backend image: `spleeter-local/backend:quality-v2` with the worktree mounted
  at `/webapp`; run `manage.py`/scripts via `docker run --rm --entrypoint
  python3.11 -v "$PWD:/webapp" -w /webapp`.
- Frontend image: `spleeter-local/frontend:quality-v2`; use `--entrypoint sh`
  and mount current `frontend/src` plus the four `frontend/test-*.js` files into
  `/webapp/frontend`, run all Node tests then `npm run build`.
