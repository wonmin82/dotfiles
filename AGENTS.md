# AGENTS.md

Follow explicit user and applicable path-specific instructions within scope. Inspect actual code, docs, tests.

## 1. Project and principles

Supports macOS (Apple Silicon/Intel), Ubuntu, Synology DSM, Vim, Zsh. Default: `main`.

Prefer correct, safe, simple, portable, maintainable root-cause solutions. Reuse existing code/standard features; maintain a single source of truth (SSOT). Avoid duplication, needless abstractions/state/dependencies/options/compatibility layers. Remove obsolete code; preserve behavior and scope. Never trade safety for brevity or speculative speed.

## 2. Coding and compatibility

- English identifiers/new comments/docs/commits/PRs; reply in user's language. Follow existing style; focused functions, actionable errors; preserve useful comments, permissions, line endings.
- Installers/libraries: Bash 3.2 (macOS system Bash), any working directory. Quote expansions; argument arrays; avoid `eval`, unsafe splitting and needless output parsing.
- Preserve error semantics; assess shell options (`set -e`, `set -u`, `pipefail`), traps, exit codes, cleanup, recovery before changing; no strict mode just for style.
- Native Zsh syntax; minimal non-interactive-safe `.zshenv`; interactive initialization only in interactive shells; respect user settings/bindings.
- Preserve supported platforms; account for ARM/Intel/Rosetta, GNU/BSD, filesystem/terminal differences. Prefer capability detection; isolate platform-specific logic.

## 3. Installer architecture

Small entry points; `lib/` separates detection/planning/file operations/app paths/output. Separate what from how; plans/conflict checks share declarations, no duplicate inventories or arbitrary blacklists.

Use simple Bash manifests, not custom DSLs/parsers. Trusted declarations have no installation operations, external discovery, or unrelated side effects; engine validates all targets including dynamic paths/overrides. Discover only explicit deployment trees of intended files (no docs, fixtures, temporary files, editor backups); deterministic validated per-file expansion. Prefer explicit declarations if recursion broadens scope. Never replace whole destination directories or prune unmanaged files.

Preserve `README.md` CLI/exit codes: default creates missing managed files, preserves differences; force verifies backups before replacement; initialize-only never overwrites; unmanaged untouched; repeat idempotent. Dry-run: same plan/applicable checks, no writes/backups/locks/login-shell or privileged changes. Real runs may revalidate under lock. No removed options without explicit need.

## 4. Safety and ownership

Enforce documented source/target, ownership, permissions, types, conflicts, symlink/hard-link checks. Preserve safe metadata, verified backups, locks, revalidation, safe publication, cleanup. Report partial failures/recovery; no unsupported transactionality/race-free claims.

Distinguish managed/initialize-only/user data. Preserve databases, credentials, history, local settings, generated state; respect overrides, macOS keyboard maps/`.zshenv` policy, Synology login, Vim local settings. No deletion merely because sources disappear. No personal paths/secrets in shared config.

Ordinary installation unprivileged; Ubuntu user/system scopes independent. Privileged installation only trusted checkout/designated destinations; no implicit sudo or login-shell changes without explicit option.

Repository edits do not authorize deployment. Without explicit permission, no actual user installs, external startup/global Git/system/login-shell/user data changes, host package install/upgrade/removal, existing service/tmux changes, or unrelated file/lock/backup deletion. Use isolated resources. Dry-run is not deployment authorization.

## 5. Runtime and performance

Optional tools cannot become required installer/unrelated runtime dependencies. Detect capabilities, reuse checks, initialize only where relevant, provide fallbacks, respect settings; missing/failed tools cannot break unrelated features. No automatic package installs except dedicated authorized setup utilities. Avoid unnecessary installer network access/repeated startup downloads/checks; no new non-interactive network access without explicit need. Preserve documented plugin install/update behavior.

Preserve iTerm2, GNOME Terminal, PuTTY, SSH, tmux compatibility. Distinguish outer/pane TERM; check terminfo; no unjustified overrides or equal-TERM capability assumptions. Preserve bindings, offer modifier/layout alternatives, isolate terminal features. Minimize startup subprocesses/scans/reinit; defer safely, justify caches, measure speedups comparably.

## 6. Verification

Never test actual user resources. Use existing harness, temporary homes, deterministic fixtures, disposable privileged containers, separate tmux sockets, offline tests by default. HOME alone is insufficient: isolate inherited overrides, XDG/app/shell paths, Git config, executable resolution. Verify effective write paths; reuse harness, no duplicate variable inventories. Clean up only assigned/test-created resources; no unauthorized host dependencies.

Add focused regressions for observable behavior, failures, platform boundaries. Reuse Python stdlib harness; avoid needless frameworks, registries, fixtures, implementation-duplicating tests; never weaken tests merely to pass.

Use `tests/README.md` and `.github/workflows/` for commands/coverage. From root: `./tests/run.sh` (quick/native/CI modes as applicable), Bash syntax/ShellCheck, Zsh/Vim/tmux checks, `git diff --check`.

- Select by impact: focused changes use affected checks; broad/uncertain changes focused then full applicable suite once final code ready. Platform/runtime: applicable native checks; performance: comparisons.
- Use the [verification watcher](docs/codex-watch.md) for supported local tests and CI waits expected to take 30 seconds or longer. Keep the same job ID, keep watched inputs stable, and avoid duplicate jobs and repeated status polling. Use the runner's measured parallel defaults or choose an explicit worker limit for comparisons.
- Docs only: content, commands, paths, links, diff. Failure fixes: failed/affected checks first. Rebase/conflicts: assess delta since last validation and test affected scope.
- Commit/push/PR creation/body edits/merge preparation alone do not require repeat tests. Reuse success only if relevant code, dependencies, config, conditions unchanged/applicable. Respect explicit requests and mandatory CI. Group pushes; use CI wait commands rather than frequent polling.

Report actual commands/results, SHA/tree, pass/fail/skip/unavailable/not run and reasons, native/simulated/manual coverage, pre-existing/new failures, reuse justification. Separate local/latest HEAD/post-merge CI; old CI is not new HEAD evidence. No invented results/counts or suppressed failures. Missing native environments are limitations, not verified support or automatic implementation failure; merge gates apply.

## 7. Documentation

Align code, CLI help, examples, tests, and docs. Update relevant READMEs for behavior, usage, compatibility, migration, recovery. Prefer existing docs; no proposals as implemented. AGENTS.md contains durable policy, not detailed specs or temporary plans.

## 8. Git workflow

Before edits, inspect repo root, branch, `git status --short`, staged/unstaged/untracked changes and relevant code/docs/tests/issues/PRs. Preserve user work, no auto-stash/reset/overwrite/deletion. Inspect overlaps; stop if preservation is unsafe. Check worktrees before switching/rewriting.

- For new independent development, fetch and start from the latest target (normally `origin/main`). Use separate branches for distinct changes and open separate PRs when requested. No needless fetch/branches for plans, explanations, inspection, reviews. Offline: safe authorized local work only, disclose stale refs; no sync/readiness claims.
- Use the `codex/` prefix by default. Name new work branches `codex/<issue-number>-<short-description>` when an associated issue exists, or `codex/<short-description>` otherwise. Use a concise, specific English kebab-case description with lowercase letters, digits, and hyphens. A commit type, date, or username is optional. Examples include `codex/43-standardize-git-conventions`, `codex/42-improve-shell-initialization`, and `codex/update-documentation`. Honor explicitly requested branch names. Keep the existing branch when updating a PR or resuming work. Apply this convention only to new branches.
- No direct `main` commit/push unless explicit. One purpose per commit; stage intended files explicitly, inspect `git diff --cached`; exclude unrelated work, secrets, personal data/paths, artifacts and temporary files.
- Review-only (including final review): inspect code/diff/history/remote, non-destructive fetch, isolated checks/reproductions outside existing worktree. Review latest available target; report sync needs. No product edits, existing worktree changes, commit, rebase, push, PR mutation, or GitHub review publication without authorization.

### Rebase and history protection

For authorized merge preparation/merge or PR updates needing sync:

1. Verify actual PR head/target repos and branches; fetch refs, record reviewed remote head SHA. Do not assume `origin` is head remote (forks).
2. Verify all reviewed remote changes are included or intentionally preserved before rewriting; a matching lease alone does not prove preservation.
3. Rebase on latest target unless already incorporated; no target-branch merge substitute. Preserve order/messages except integrated/redundant commits; review omissions, duplication, unintended changes; reassess checks.
4. Resolve routine conflicts preserving both intentions within scope. Stop/report new behavioral, architectural, security or data-protection decisions outside scope. Never publish partial rebase.

For authorized rewriting of published commits, push to verified head remote with reviewed pre-rewrite SHA:

```sh
git push \
    --force-with-lease="refs/heads/${branch}:${expected_remote_sha}" \
    "$head_remote" "HEAD:refs/heads/${branch}"
```

No unconditional `--force`. On lease failure inspect/reconcile remote changes; never simply refresh SHA and retry. No amend/squash/reorder/history rewriting outside scope or solely for new conventions. Account for predecessor PR changes without duplicates. No unauthorized destructive operations or protection bypasses.

## 9. Commit messages

Every newly authored commit, even small fixes/docs, requires English subject and structured body. Use `type(scope): concise change summary` or `type: concise change summary` under this repository's Conventional Commits-inspired convention. Scope is optional for all commits, including merges. Use it only when it helps describe the change. Types: `feat`, `fix`, `refactor` (no intentional behavior change), `perf`, `docs`, `test`, `style` (format only), `build`, `chore`, `ci`, `revert`, `merge` (actual merges only).

Write a concise, specific, single-line imperative subject, preferably lowercase after the prefix, without a final period. Aim for 50 display columns and review subjects over 72 display columns for concision. Count the full subject, including the type, optional scope, punctuation, spaces, and PR number when present. Treat both thresholds as flexible readability guidelines and preserve necessary meaning. Blank lines between subject/body and headings/content. One line per paragraph/bullet unless structure requires; no arbitrary wrapping or split paths/URLs/commands/identifiers. No decoration/repetition.

```text
type(scope): concise change summary

## Motivation

- Reason for change.

## Changes

- Significant changes and observable effects.

## Validation

- Actual commands/results; unexecuted checks and reasons.

## Impact and Follow-up

- Compatibility, migration, operational changes or remaining work.
```

First three sections mandatory, last optional. Replace placeholders; describe final staged behavior, not discarded approaches, conversation history or filenames alone. Include relevant dependency versions, breaking changes/migrations, reverted commit/reason. Neutral refs (`Refs #20`) unless closure authorized and issue resolved. See Section 6.

For a PR merge, use `merge(scope): concise change summary (#PR_NUMBER)` or `merge: concise change summary (#PR_NUMBER)`. Require the PR number only for PR merges. Same body/format; summarize integrated change, not concatenated commits or unchanged default message. Adapt reviewed PR description; actual pre-merge checks/CI only. Authorized squash: ordinary format/type; rebase merge: preserve messages, no synthetic message. Neither generally preserves original SHAs. No retroactive rewriting. Uncontrollable external/server messages: Section 10.

Use `git commit -F "$commit_message_file"` (UTF-8 subject/body, actual newlines, untracked temporary file). Verify diff/message/evidence/refs; inspect `git log -1 --format=full`.

## 10. Pull requests

### Creation and review

Default base `main`. Review full target-relative diff/evidence, group pushes, check latest HEAD CI, fix failures within scope. English title describes overall result; keep title/body current:

```markdown
## Summary

Motivation and overall result.

## Changes

- Major changes and design decisions.

## Validation

- Actual results, unexecuted checks with reasons, limitations.
```

Include relevant compatibility/migration/issues/follow-up; no concatenated commits. Closing keywords/associations only for authorized, fully resolved issues.

Review per Section 8 for correctness, regressions, installer/data safety (Section 4), compatibility, complexity, performance, tests/docs. Report severity/location/trigger/impact/evidence/correction; distinguish defects, risks, preferences. Prefer independent review for high-risk filesystem/privilege/data changes if available; no blanket multi-agent requirement or false independence.

### Automation and merge

Before PR updates/pushes, merge-triggering reviews, or merge, check auto-merge/queue, auto branch deletion, closing keywords in PR descriptions and existing/proposed commits (including merge/squash), and closing associations. Neutral refs differ. If state unverifiable or effects exceed scope, stop/report and obtain authorized alternative. No silent automation/settings changes or unauthorized merge/cleanup. Deferred merge needs authorization; queue entry is not completion.

Merge only on explicit request. Apply Section 8 rebase policy subject to server requirements. Review final diff/evidence; record HEAD and target SHA. Gates: non-draft, conflict-free, target incorporated as required, required latest HEAD CI/approvals, no unresolved blockers, current description/evidence, authorized effects, correct message. Queue integration checks may run server-side; no premature success claims.

Resolve discussions by corrections/evidence. Recheck HEAD/target immediately before merge; changes require renewed sync/review/validation assessment. Client checks cannot eliminate races; never bypass protections/checks/queues.

Default merge commit preserving individual commits/messages; squash/rebase merge only if explicit. Pre-merge rebase differs from GitHub rebase merge. Supply subject/body for merge/squash. Ordinary merge in verified target repo:

```sh
gh pr merge "$pr_number" --merge \
    --match-head-commit "$head_sha" \
    --subject "$merge_subject" --body-file "$merge_body_file"
```

`merge_body_file` contains body only, unlike `commit_message_file`. HEAD guard does not pin target SHA. If required server procedure cannot support method/message, report and obtain authorized alternative unless already granted; never bypass protection.

### Post-merge

Confirm integration, SHA(s), messages, merge parents (squash/rebase: changes, not original ancestry), target CI, automatic cleanup. Report pending/failing/unavailable/unexpected outcomes. Delete only authorized integrated branches; check local changes/worktrees. Fetch/fast-forward local target if appropriate; report divergence, no force-reset. Close/modify issues only within scope and after requirements met. Report PR link, commits, checks, cleanup, sync, limitations.

## 11. Authorization and completion

Inspect, edit narrowly, review, validate, document, perform authorized Git/PR work. Prefer reversible decisions; explain assumptions.

| Request | Authorized scope |
| --- | --- |
| Plan/proposal/prompt | Deliver material; no edits |
| Review | Read-only inspection, isolated checks, findings |
| Implementation | Requested edits/validation |
| Commit | Commit authorized changes |
| PR create/update | Necessary branch, commit, push, PR operations |
| Publish review | Specifically authorized comments/decision |
| Merge preparation | Sync/rebase/update PR, verify readiness |
| Merge | Required preparation and merge |
| Branch deletion/issue closure/deployment | Explicit authorization only |

Authorization covers necessary ordinary steps/routine conflicts, not scope expansion, new material decisions, deployment, package installation, or unauthorized history/destructive operations. PR creation/update does not authorize merge; merge does not authorize cleanup. Do not ask again for granted approval.

Complete authorized deliverables/workflow; preserve contracts, verify or report limits, align docs, exclude unrelated edits. Distinguish implementation, validation, readiness, actual merge, post-merge checks; unmet gates prevent readiness. Report changes, reasons, evidence, Git/PR results and limitations; disclose failures/assumptions.
