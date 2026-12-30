# Clean up verification environments and worktrees

Clean up this task's disposable resources without waiting for a separate
request. The coordinator accounts for resources left by its workers.
Honor explicit retention requests and authorization limits.
If ownership, use or preservation is uncertain, keep the resource and report
the reason. Never infer ownership from a name, age or Git ignore rule.

## Separate evidence from temporary state

1. Record each temporary path, owner, purpose and last consumer in the existing
   task notes. Choose a private, task-specific directory outside the disposable
   checkout for evidence, for example `local/<task>/evidence/` in a retained
   checkout. Follow [artifact management](../../engineering-artifact-management/SKILL.md)
   and the repository's access and retention rules.
2. Keep the required fresh installs, interpreter and adapter matrix, process
   isolation, independent reviews and acceptance checks. Use disposable
   environments for separate installs. Never substitute a previous installation,
   skip a check or combine independent roles to reduce disk use.
3. Save the tested revision or exact diff, commands, tool versions, dependency
   locks, selected extras, inputs, outcomes and limitations. Retain required
   logs, failures, reproductions, review verdicts and artifact identities.
   Preserve original files needed for replay. A digest alone cannot replace
   them. Keep secrets out of reports.
4. Reopen retained evidence from outside the disposable paths. Verify copied
   files against their originals by digest, check links and confirm the handoff
   does not rely on a symlink back into the checkout. Preserve the originals
   if verification fails.

## Release each environment after its last use

On success, failure or cancellation, capture the outcome before teardown.
In scripts, use scoped temporary directories or teardown on exit without
masking check failures. Wait for checks, reviewers and other consumers to
finish. Stop only task-owned services. Remove per-run virtual environments,
installed dependencies, build output, caches and temporary test data only
when their paths and ownership still match the task notes. Do not follow
symlinks into other locations. Keep user environments, shared toolchains,
package stores, shared caches and any state needed to diagnose, resume or
reproduce a result.

For example, after a wheel check, keep the required wheel, install record
and results. Release its virtual environment while other checks continue
in their own environments. On resumption, recheck any pending cleanup
against the task notes before proceeding.

## Retire a completed linked worktree

1. Finish the assigned review and hand off its evidence. For an implementation
   intended to merge, wait for the merge and required integration checks.
   Keep unfinished work and preserve the reviewed commits on a retained ref.
   For a squash, verify the integrated change separately from commit ancestry.
2. From a retained checkout, inspect `git worktree list --porcelain`. Match
   the exact path, branch or detached HEAD and revision. Protect the primary
   checkout and any pre-existing, locked or active worktree. Never remove a
   parent directory while it contains another worktree.
3. Inspect `git -C "$path" status --porcelain=v1 --untracked-files=all --ignored=matching --ignore-submodules=none`.
   Check inside ignored directories, including `local/`. Git can remove ignored
   evidence even without force. Stop for staged, modified, untracked or
   unclassified files. Recheck ownership, activity and the revision immediately
   before removal.
4. Run `git worktree remove -- "$path"` for that worktree only. Never force
   removal, delete branches, run a global prune or sweep other task directories.
   Verify that the path and registration are gone and the evidence still opens.

Report removed resources and any retained paths, reasons or cleanup failures
in the normal handoff. Keep the verification outcome separate from cleanup.
If reporting storage, distinguish directory size from measured free-space change.
