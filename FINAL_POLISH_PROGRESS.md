# Final polish progress

Base verified locally at eda59ae629efd64fe41bffc8ac665cf91a3a331d. Created the isolated rebuild worktree. The original final-polish branch was left intact.

## Queue ordering

Added a nullable rank override. Existing rows and new submissions use their original sequence until moved. Reorder, claim, and cancellation share the existing write gate. Worker startup preserves rank and still requires explicit queue activation for unfinished work.

Verified 12 queue tests, six crash recovery boundaries, concurrent reorder/claim/cancel, frontend queue tests, TypeScript, Django check and migration consistency in disposable offline containers.
