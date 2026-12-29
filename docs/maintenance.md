# Maintaining the fork

The default branch is `master`. The two features share `refactor/separation-runner` for clean interpreter startup, reliable cancellation, isolated build tags, build-context exclusions and lightweight CI. Each feature includes the prerequisite and works on its own. `integration/deformer-rocm` merges both and carries the combined launch script, test report and contributor notes. Keep personal configuration and recordings out of every branch.

## Sync without rewriting history

Use Bash in the original checkout. These commands assume its linked worktrees under `.worktrees`. Do not initialize a new clone. Verify identity before pushing. If the owner or parent is unexpected, stop.

```bash
set -euo pipefail
root=$(git rev-parse --show-toplevel)
cd "$root"
owner=$(gh api user --jq .login)
test "$(git remote get-url --push origin)" = "https://github.com/$owner/spleeter-web.git"
test "$(gh api "repos/$owner/spleeter-web" --jq .parent.full_name)" = JeffreyCA/spleeter-web
git remote -v
git worktree list
git status --short
git fetch upstream
git fetch origin
git log --oneline --left-right origin/master...upstream/master
git log --oneline --left-right master...upstream/master
git merge-base --is-ancestor origin/master upstream/master
git merge-base --is-ancestor master upstream/master
git push origin refs/remotes/upstream/master:refs/heads/master
```

An ancestry check fails on divergence. Inspect the unique commits and preserve them on a separate branch before deciding how to reconcile the histories. Never force-push. To advance the local default, first check whether upstream changed any locally modified path, especially the Nginx template. Leave the local checkout as-is if an update could interfere with your edits. The remote fast-forward above and feature merges do not depend on switching your working directory.

```bash
git diff --name-only master..upstream/master
git status --short
git switch master
git merge --ff-only upstream/master
```

Do not stage the disabled template or its tracked counterpart. Avoid global staging and stash operations. For each feature first fast-forward from the fork to preserve changes from other machines. Resolve divergence explicitly before proceeding.

```bash
w="$root/.worktrees"
git -C "$w/runner" merge --ff-only origin/refactor/separation-runner
git -C "$w/runner" merge --no-edit upstream/master
for tree in deformer rocm; do
    git -C "$w/$tree" merge --ff-only "origin/feature/$tree"
    git -C "$w/$tree" merge --no-edit refactor/separation-runner
done
git -C "$w/integration" merge --ff-only origin/integration/deformer-rocm
git -C "$w/integration" merge --no-edit feature/deformer
git -C "$w/integration" merge --no-edit feature/rocm
```

If a merge conflicts, work only in the affected linked checkout. Use `git status` and `git diff --name-only --diff-filter=U`. Inspect the base and each side using `git show :1:path`, `git show :2:path` and `git show :3:path`. Edit the conflicting files, stage only resolved paths with `git add -- path`, inspect `git diff --cached` and use `git merge --continue`. Resume at the next command. Preserve old migrations. If upstream adds a different 0014, review both operations and create a merge migration where appropriate. Validate the combined schema against a disposable copy.

Run the [backend tests](deformer.md#tests), build the frontend in each affected checkout, check both standalone deployments and repeat the [GPU probe](rocm.md) before publishing. The integration checkout has [local build and rollback commands](self-hosted.md). To audit and push once tests pass, from the original checkout run

```bash
for branch in refactor/separation-runner feature/deformer feature/rocm integration/deformer-rocm; do
    git -c core.whitespace=cr-at-eol diff --check "upstream/master...$branch"
    git diff --stat "upstream/master...$branch"
    git log --oneline "upstream/master..$branch"
done
git diff refactor/separation-runner...feature/deformer
git diff refactor/separation-runner...feature/rocm
git diff feature/deformer..integration/deformer-rocm
git push origin refactor/separation-runner feature/deformer feature/rocm integration/deformer-rocm
```

No accepted upstream PR is required for this workflow. Continue to merge future upstream changes via the shared branch, with independent review and verification of each feature.

## Optional upstream submissions

No submission is automatic. Review the [DeFormer draft](pr-deformer.md) and [ROCm draft](pr-rocm.md), update results for the current commits, and check upstream templates, CI and related work again. The initial base included [media recovery](https://github.com/JeffreyCA/spleeter-web/pull/1973) and [BS-RoFormer download changes](https://github.com/JeffreyCA/spleeter-web/pull/1946). Compare dependency changes against [the torch upgrade discussion](https://github.com/JeffreyCA/spleeter-web/pull/1942). No dedicated DeFormer or ROCm implementation surfaced in the issue and PR searches at review time.

The first PR includes the common commits. Prefer landing the prerequisite once or waiting for the first feature to merge and syncing the second branch before opening the second PR. Check the resulting three-dot diff for duplicate changes, particularly after squash merges. Keep deployment-specific integration commits out of both submissions. Attach only reviewed synthetic UI screenshots if desired. The following commands **send public pull requests** and are for the owner to run only when ready.

```bash
owner=$(gh api user --jq .login)
gh pr create --repo JeffreyCA/spleeter-web --base master --head "$owner:feature/deformer" \
    --title "Add optional Meta DeFormer inference and twelve-stem mixing" \
    --body-file "$root/.worktrees/integration/docs/pr-deformer.md"
gh pr create --repo JeffreyCA/spleeter-web --base master --head "$owner:feature/rocm" \
    --title "Add opt-in ROCm inference for Demucs and BS-RoFormer" \
    --body-file "$root/.worktrees/integration/docs/pr-rocm.md"
```
