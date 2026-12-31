# Final polish rebuild

Base feature/final-polish-rebuild on eda59ae629efd64fe41bffc8ac665cf91a3a331d. Validate and commit each milestone in order.

1. Persist queue ranks under the existing claim and control lock.
2. Persist attempt-scoped elapsed time and estimate from durable progress without changing inference behavior or artifact identities.
3. Submit files and folders through the existing render queue with per-item idempotency and isolated failure cleanup.
4. Automatically load stems using the existing Tone.js mixer and shared clock.
5. Offer authenticated local folder opening from published metadata, with a copy fallback.

Use a separate preview and disposable data. Verify upgrades against baseline-generated artifacts, run regressions and browser checks, then push the rebuild branch to the personal fork.
