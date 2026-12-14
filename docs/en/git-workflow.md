# Git Workflow Contract

Shared by Codex and Claude Code. Use native Git and GitHub capabilities; commit skills own local verification and commits.

## Task isolation

- Never commit or push to the default branch. Every change reaches it through a pull request. This rule is absolute; the rest of this section is guidance.
- Work on a branch other than the default. A dedicated task branch is preferred when the change will become its own pull request, but a long-lived general branch such as `workspace/<agent>` is fine for ongoing, exploratory, or multi-step work. Read-only work needs no new branch, and explicit user checkout instructions take precedence.
- Before writing changes for a new request, fetch `origin` and build on the latest default branch, so work does not duplicate or conflict with changes merged elsewhere. An independent request starts a new task branch, in a new worktree when the current one holds other work, from the fetched default branch; do not add it to a branch whose commits belong to another open or squash-merged PR. Follow-up work on the same task updates that task's branch instead: rebase onto the default branch while its commits are unpushed, and merge the default branch in once they are pushed, because rebasing pushed commits requires a force push. Report when the default branch cannot be refreshed.
- Use a separate worktree when isolation helps. Place worktrees under `<primary-checkout>/.worktrees/<name>/`, not `.tmp/`, and resolve this path from the primary checkout even when operating inside a linked worktree. Reserve `.tmp/` for temporary reports, probes, and disposable artifacts.
- Keep one primary writer per worktree. Before reusing an existing worktree, check its ownership and uncommitted changes.
- Preserve unrelated work. Subagents operate within the parent-assigned scope; they do not independently publish or integrate changes.

## Worktree lifecycle

Worktrees belong to the session that created them, with ownership recorded in its task report or handoff. An inventory provides evidence, not ownership or deletion authorization. Apply this section before creating a worktree and before reporting completion; do not rely on an optional session hook to enforce it.

1. **Reuse one checkout per task branch.** Follow-up work reuses its existing worktree after checking ownership and changes. Prefer `git show`, `git diff`, or `git archive` for read-only inspection of another commit. Do not create another worktree for a branch that already has one.
2. **Inventory before creating.** Run `uv run python scripts/worktree_inventory.py --repo <checkout>` from a checkout containing the tool. It reports paths, branch or detached HEAD, commit and date, PR state and head/base evidence, tracked changes, untracked files, and ignored file bytes. Registered nested worktrees are excluded from their parent's byte scan and measured separately. GitHub lookup uses authenticated `gh`; `--no-pr` supports offline or other-host use, and `--json` provides a reusable report. For another host, verify its PR/MR state separately. Unavailable or ambiguous evidence is unknown, never proof of no PR or a safe cleanup candidate. PR state, not task-commit ancestry, establishes a merge; squash merges need not contain the task commits. A mismatch between the current HEAD and the PR final head blocks cleanup based on that PR.
3. **Remove session-owned probes before reporting.** A detached checkout used only to inspect, reproduce, or verify a commit lasts only for that session. Record findings first, check preservation and ownership, then remove it using normal Git or the host's lifecycle tool. This contract authorizes removal only of probes created by the acting session; never force removal. A detached inventory entry alone does not prove a disposable probe. If a probe must survive for a reviewer, name it `probe-<task>-<sha>` and record its path, owner, purpose, and removal condition in the handoff. Clean your own merged task worktrees under [Post-merge cleanup](#post-merge-cleanup) before adding another, when that project has authorized it; otherwise report the required owner decision.
4. **Keep a budget of five worktrees per session.** The primary checkout does not count. Before exceeding five, clean eligible session-owned resources or tell the owner why each retained checkout is still needed. Other sessions' worktrees are not yours to clean or count as your holdings.
5. **Report potentially abandoned work.** If a worktree has no PR and its latest commit is at least seven days old, summarize its contents and known ownership to the owner. Commit age alone does not establish inactivity: consider uncommitted work and session activity. Do not delete it without the owner's decision.
6. **Preserve before removal.** Inspect tracked changes, untracked files, and needed ignored data; clean status does not prove ignored data is disposable. A merged PR is not a cleanup signal for a research worktree: it must also reach the [delivered and safe-to-clean states](research-program.md#delivery-states), and the inventory's `cited_by` list shows tracked files on `main` that still cite the worktree. Inventory byte totals are not a preservation audit and omit ignored files inside tracked submodules; stock-research additionally follows [Data And Worktrees](stock-agent-operations.md#data-and-worktrees). Check processes, initialized submodules, and linked directories before removal; do not follow links into shared data or force removal of initialized submodules. Move only your needed artifacts to their canonical home within authorized scope, or report the preservation blocker and retain the checkout. Never delete shared or unowned resources. In the completion report list each session-owned checkout as open PR, merged and removed, or retained with a reason; explicitly report when no worktree was created.

## Delivery authorization

- **Current scope (owner instruction in AGENTS.md for this repository):** PR delivery is enabled for `TaiwanCCyoyo/stock-research`, using `https://github.com/TaiwanCCyoyo/stock-research.git`, base `main`, with the owner's own GitHub identity `TaiwanCCyoyo`. Merging and repository settings remain with the owner (merging may be delegated to Jean). CI and hosted Codex review are active; branch protection has not been verified for this repository. This is a workflow boundary, not server-enforced separation.
- **Producer repository (`TaiwanCCyoyo/stock-data-downloader`):** delivery there has not been independently confirmed for this repository. Ask the owner before publishing a producer branch or PR; then follow the [submodule handoff](stock-agent-operations.md#submodule-development-and-delivery).
- **Historical records (predecessor repository `<legacy-repository>`; they grant nothing here):**
    - 2026-10-05: research-driven data-structure PRs to the producer repository, followed by a consumer gitlink PR in the predecessor repository.
    - 2026-10-08: the architecture-review implementation task and its producer f8feec7 gitlink delivery, which is complete.
- Only explicit owner instructions may enable or change delivery status, destination, base branch, publishing identity, reviewer roles, or merge authority; workflow-improvement permission cannot grant these powers. Repository edits alone are not owner approval. The owner may enable standing PR delivery by replacing the current-state bullet with the approved repository/remote, base branch, permitted publishing identity, and enabled status after completing [PR setup](pr-setup.md). Copying this starter kit or detecting credentials does not enable delivery.
- Once enabled, an implementation request authorizes the main agent to push its task branch and create/update that task's PR, including review fixes, without repeated confirmation. Local-only requests override this authorization. Report the PR and actual check status; a local commit is not a delivered PR.
- Use only the approved destination and identity across Git, CLI, and plugins. If unavailable or rejected, preserve the local result and report the blocker; do not switch credentials or broaden permissions. Platform permission controls still apply.
- Agent-authored commits use the owner's configured Git identity. Mark agent work through the task branch name and the commit message instead; do not change the owner's global Git identity or rewrite existing commits solely to change attribution.

## PR descriptions and decision records

A PR must stand on its own for a reader who has not seen the originating chat.
Explain the concrete user problem and why it matters, the selected direction and
resulting behavior (a before/after example when useful), the actual scope and
dependencies, and the verification performed with remaining limitations. Scale
the length to the change: a small fix can cover these in a few sentences. A list
of changed files or passing tests alone does not explain the change.

For work spanning multiple PRs, keep one linked decision/delivery record in the
repository's established documentation location. Record the agreed outcome,
ownership boundaries, planned PR slices and dependencies, acceptance criteria,
and actual PR links/status as they become available. Record decisions and their
reasons, not a raw chat transcript. Planned slices are not opened PRs; do not
create empty branches or placeholder diffs just to reserve PR numbers.

Before delivery, reconcile the PR title/body with the final diff and actual
validation. Update them when review materially changes the solution. Distinguish
planned validation from completed checks and local review from hosted review;
never imply acceptance from an older head. Batch coherent description updates
because metadata edits trigger CI. The PR template is a writing aid, not another
automated gate or permission to change reviewers, merge, or deploy.

Apply this to new PRs and agent-owned open PRs being revised. Existing merged PRs
remain historical records; do not bulk-rewrite their motivations or invent an
original rationale. When an older PR is relevant, link its evidence and record
what is known and unknown in the new change.

## Review and integration

- A review request authorizes analysis and a report. Publishing review comments or a formal approval requires explicit authorization or an owner-enabled reviewer role scoped to the repository. Review authority does not include merge authority.
- Review the PR's current head commit and identify it in the result. New commits require renewed review; an internal reviewer report is not a GitHub approval.
- Agent sessions must not directly push the default branch, bypass quality gates, or change repository rules. Merging belongs to the owner, who may delegate it to Jean; it must go through a PR whose required checks pass.
- Force pushes, history rewrites, discarding work, and deleting branches/worktrees require explicit authorization. [Worktree lifecycle](#worktree-lifecycle) authorizes only the acting session's preserved inspection probes; [Post-merge cleanup](#post-merge-cleanup) covers only the specified merged-task cleanup. Before authorized cleanup, verify the task result is preserved and no other session owns the worktree.

## Which PRs need the owner

Most PRs do not. **Default:** bug fixes, refactors, tooling, hook/skill/agent configuration, docs,
dependency updates, tests, and execution that an already-agreed scope explicitly authorizes need
no owner question and no owner notification. Direction confirmation does not authorize market
computation: the mission, preregistration and execution authorization apply as before. Individual
UI or report acceptance, and anything that truly needs human judgment, still go to the owner. When checks pass and review is
addressed, the owner or Jean can merge; the PR description saying _why_ is enough.

**Exception, few and deliberate:** a direction change. That means a new research direction's
direction draft (purpose, fake headline, scope), a change in where the product is going, or
overturning an agreed direction. Only these need the owner to understand and confirm: the owner
merges the PR himself (verifiably him, on the revision he read: the merge is the consent, evidence recorded afterwards), or, when Jean merges or the actor cannot be told apart, the owner explicitly confirms that revision first in conversation or by voice. The PR
body is a plain-language decision record (what was decided, why, which option was given up and
why, the owner's words with dates), not checkboxes. Everyone acts as the same GitHub login, so
a shared login, bot or merged state alone is never evidence; the draft records an `owner_confirmation` (`owner_verified` or `relayed_by_jean`) with a
privately checkable source, see
[direction drafts](direction-drafts.md#github-discussion-and-confirmation).

If unsure whether a PR is a direction change, ask the owner in one sentence in the conversation.
Do not default to "needs confirmation".

**Looking back.** A PR implementing or executing a direction links its direction PR in the
description. When the product drifts from what the owner expected, compare the direction PR's
decision record with the later PRs' "why" to tell a communication problem from an execution
departure ([details](direction-drafts.md#retrospective-communication-or-execution)).

## PR follow-through

For an authorized implementation PR, the main agent owns the following work without waiting for another user reminder. A review-only or status-only request remains read-only unless the user also authorizes implementation.

1. After opening the PR, wait for initial CI and the configured review. For initial and renewed review, prefer a tool that waits for status changes when available; otherwise sleep between status queries, starting at three minutes and backing off to five minutes while review is still running. These are polling intervals, not completion deadlines. Keep waits interruptible and within host limits; report meaningful changes rather than unchanged polls. If review does not start or an external blocker prevents progress, report the exact pending state instead of claiming completion.
2. Assess findings against the current diff. Fix valid issues within the authorized scope, verify the changed behavior, and push the fix. Bring disputed findings, scope expansion, or authorization decisions to the owner; do not blindly apply suggestions or dismiss them to clear a gate.
3. Once a finding is fixed, verified, and pushed, promptly resolve its review thread without waiting for renewed review. An outdated thread or successful CI alone does not prove that the finding is fixed. Re-read the thread list to confirm resolution and catch remaining discussions. Resolving a thread is neither review approval nor a guaranteed review trigger.
4. After resolving addressed threads, confirm that the configured review has started for the latest head and wait for current-head required checks and renewed review. Handle any new findings through the same cycle. Report completion only when required checks pass, review is complete, and no review threads remain unresolved; otherwise report the remaining blocker or owner decision. Include the PR link and verified head; merging remains with the owner (or Jean).

This follow-through authorizes resolving addressed threads on the implementation PR. It does not authorize formal approvals, resolving disputed or unfixed findings, merging, or changing repository rules.

## Post-merge cleanup

**Current post-merge cleanup (AGENTS.md operating contract):** after verifying from the PR state that a task PR merged into `main`, update local `main` and clean the acting session's own task branch, remote task branch and worktree, preserving project data and production safeguards; unrelated or shared resources remain outside scope. **Historical record:** the owner's 2026-10-05 standing cleanup authorization was granted for the predecessor repository `<legacy-repository>` and grants nothing here by itself. Cleanup adds or revokes no producer-development or delivery authority.

1. Verify the PR's merged state, destination repository, base `main`, final head, and merge commit from GitHub. Fetch `origin` and confirm that `origin/main` contains the merge commit; a closed PR alone is insufficient, and squash/rebase merges need not contain the original task commits.
2. Identify the exact task branch and worktree paths from Git's worktree inventory. Confirm that no other session uses them, their branch tips still match the merged PR's final head, and no uncommitted, untracked, or needed ignored files would be lost. Preserve needed files before removal; if ownership or preservation is uncertain, leave the affected resources intact and report the blocker.
   Before removing or reusing the worktree, inspect its Dashboard preview registrations and complete [preview closeout](development-previews.md#preview-closeout). Retire a merged single-PR listing independently of worktree retention. Keep integrated previews with pending linked PRs or owner acceptance, and record why; a reused directory name does not establish PR identity. Report retired and retained preview IDs with the cleanup result.
3. Update local `main` in its existing checkout, or switch an available clean checkout to `main`, only when no other session is writing there. Run `git -c submodule.recurse=false pull --ff-only origin main` and verify local `main` matches the fetched `origin/main`. If local `main` has changes or diverges, stop cleanup and report; do not reset, stash unrelated work, or create a merge commit to force the update.
4. From a surviving checkout, remove only the verified task worktree and switch any surviving task checkout off the task branch before deleting it. Delete its local branch and the corresponding `origin` branch if it still exists; guard remote deletion with an explicit lease against the verified final head so newer commits cannot be removed. For squash/rebase merges, a forced local branch deletion is authorized only after the preservation checks above. Do not force worktree removal or delete unrelated branches, shared worktrees, or the primary checkout. Use the host's lifecycle tool for host-managed worktrees.
5. Report the updated `main` commit and removed or retained resources. If a resource cannot be safely cleaned up, preserve it and report why.

### stock-research data and production safeguards

- Before removal, resolve the absolute worktree path and confirm it is the verified task checkout. Follow [Data And Worktrees](stock-agent-operations.md#data-and-worktrees) to check for symlinks or NTFS junctions, at `stock-data-downloader/data/` and any retained legacy `stock-data-downloader/data/`; never let recursive removal traverse a link into canonical data. Preserve needed ignored research inputs/results and producer artifacts. Shared data that exists only in a worktree requires the [canonical-data handoff](stock-agent-operations.md#canonical-data-updates) before cleanup; a clean Git status does not prove that data is disposable.
- Updating stock-research `main` must not recursively update the primary producer checkout. Before changing production files, apply the existing [deployment gates](stock-agent-operations.md#deploying-a-data-pipeline-update). The merged producer's primary `main` update remains an authorized submodule-handoff stage when its existing clean-branch, ownership and writer-idle conditions are met; cleanup does not require reauthorization of that stage. Any necessary scheduler action or enabled-state changes retain their separate authorization requirement. If a gate cannot be satisfied, preserve the affected checkout and report the pending handoff.
- Cleanup alone does not authorize downloads, backfills, data refreshes, scheduler changes or resuming paused tasks. Do not force removal when Git or the host lifecycle tool refuses a worktree with initialized submodules; preserve it and report the limitation rather than deleting its contents manually.
