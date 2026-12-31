# Render timing and ETA

`RenderJob.elapsed_ms` stores the durable high-water elapsed working time; the
`RenderJob.timing` JSON document is scoped to the current attempt token and a
worker monotonic-clock anchor. SQLite writes are guarded by attempt and active
status, so delayed messages, stale workers and recovery cannot add an interval
twice. Elapsed time is not additive: it is recomputed from the anchor and the
persisted high-water mark.

- A worker claim starts a new attempt anchor over the persisted elapsed time.
- Checkpoint commits, stage transitions, Fission network/refinement milestones
  and throttled parent polling persist samples. Elapsed is never extrapolated
  after a hard loss.
- A cooperative pause records the interval until the safe stop and then freezes
  elapsed time. Resuming adds a new anchor. Explicit restart clears elapsed and
  timing with the checkpoint state.
- Stages are `preparing`, `loading`, `inferring`, `encoding`, `publishing` and
  the terminal states. Inference work uses the frozen execution plan: exact
  checkpoint windows for DeFormer/BS-RoFormer, window plus network/refinement
  fractional progress and cache hits for Stem Fission, and the scheduled
  member/shift/segment total for Demucs. Verification-only cache hits finish
  inference without inventing progress.
- Recent committed work rate is smoothed over the last bounded samples. ETA is
  `estimated` only with positive evidence; otherwise it is `calculating` while
  active (elapsed remains visible) or `unavailable` for paused/legacy jobs with
  no measured data. Completion is written only by successful publication.
- Interrupted publishing is finalized at the persisted elapsed high-water mark
  but is not added to completed stage-duration estimates, so a worker loss or
  pause during publication cannot turn a short interruption into an apparently
  completed publishing sample.
