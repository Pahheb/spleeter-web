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
| 3. Batch song and folder submission | Done | current milestone commit |
| 4. Automatic stem loading | Planned | pending |
| 5. Secure local file explorer integration | Planned | pending |
| 6. Regression validation and handoff | Planned | pending |

## Architecture decisions as implemented

- Additive migrations only: queue rank/revision, timing metadata, batch idempotency,
  and folder-helper eligibility are applied in the isolated preview.
- Existing separator implementations, native caches, checkpoints, and manual
  queue activation after recovery remain unchanged unless a milestone requires
  additive hooks.
- Queue ordering uses an explicit `RenderJob.rank`, backfilled from `sequence`;
  `sequence` remains the immutable submission identifier and public row number.
- Each feature is validated independently before its commit.

## Preview setup

The preview uses a fresh Compose project, fresh image tags, loopback ports,
and dedicated SQLite, Redis, media and checkpoint storage under
`.worktrees/perfdata/final-polish/`. Production and earlier quality previews are
not reused or modified.
