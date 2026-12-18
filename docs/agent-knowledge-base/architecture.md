# Architecture

## Purpose

How data flows from GitLab to the agent and back, and where the safety boundaries are.

## Data flow

```mermaid
flowchart LR
  UI[Browser UI] -->|REST| API[app.py]
  API --> SVC[service.py]
  SVC --> GL[providers/gitlab.py] -->|token from Keychain| GitLab[(GitLab API)]
  SVC --> GC[gitcache.py] -->|fetch MR refs| Clone[(~/.review-desk/repos/ID.git)]
  SVC --> TK[tickets.py] --> JR[providers/jira.py] -->|token from Keychain, read-only| Jira[(Jira Cloud)]
  SVC -->|context files + prompt| RUN[agents/runner.py]
  RUN -->|subprocess, read-only| AG[claude -p / codex exec]
  AG -->|JSON per schema.py| SVC
  SVC --> DB[(SQLite)]
```

## Review run

1. Refresh: `GET /user`, MRs with `reviewer_username=me` (repo setting `all_mrs`: every open MR, without that filter;
   each row's `reviewer` says whether I am one, from the MR's `reviewers`); per MR `state.mr_state` computes `mode` (see
   [Glossary](glossary.md)), fetching MR refs into the cache clone. Drafts are listed, not computed.
   MRs merged in the last 14 days (`MERGED_WINDOW`) get light read-only rows: one `/approvals` call each, no
   git fetch, versions or discussions. The UI shows the last `merged_days` (3/5/7/14/30, default 5, switch in Settings; 30 reads 30 days from GitLab) of them.
   Auto-refresh (`auto_refresh_min`: off/5/15/30, default 15, switch in Settings): a visible dashboard tab pings
   `POST /api/refresh-auto` once a minute; `Service.auto_refresh` starts a background `refresh_repo(quick=True)` for
   each repo with a token whose last refresh is older than the interval (several tabs don't multiply calls). Quick:
   an open MR whose `updated_at` and head SHA match the stored `gl_updated_at` / `head_sha` keeps its state and only
   re-reads `/approvals` (approvals don't move `updated_at`); merged rows already stored are kept. A failure shows
   "auto-refresh failed" on the repo and waits a full interval. The Refresh buttons always read everything.
   Auto-refresh never starts reviews.
   While a repo is read, `/api/overview` gives its `progress` (`Service.progress`: open MRs read / listed). A refresh
   started by a click (Refresh, Refresh all, “Only my reviews” off, a new repo), or running when the page opens or the tab comes back, shows it in the
   middle of the page (`asked`, `watched`, `showLoading` in `app.js`); an auto-refresh while the tab stays in view only dims the repo's Refresh button.
   Every refresh, quick ones too, reads each open MR's `/pipelines` (a finished pipeline doesn't move `updated_at`):
   `Service._pipeline` keeps the newest pipeline of the current head SHA (or the newest one if it is a merged results
   pipeline, `ref` exactly `refs/merge-requests/<iid>/merge`), else none. Re-reading one MR (review start, Publish, Approve) keeps the
   stored pipeline while the head is the same (`keep_pipeline`).
2. Review click → `reviews` row `queued` → asyncio task waits for a slot (`Service.slot`,
   limit `concurrency`, changeable at runtime in Settings).
3. Recompute state, `no-changes` ends here without an agent. Otherwise: detached worktree at head in
   `~/.review-desk/runs/<id>/code`, context in `.review-desk/` (mr.json, diff.patch, interdiff.patch, replies.json).
   With Jira set on the repo: ticket keys from source branch, title and commit subjects (`git log base..head`), up to
   3, fetched by `tickets.py` into `tickets.json`. Any Jira failure is recorded in `ticket_lookup`, never fails the run.
4. Agent runs, returns JSON; findings stored with `selected = not dropped`. Claude runs in `stream-json`, so the run
   also records what the agent used (`activity.json`, `result.agent_run`): tool counts, invoked skills, loaded plugins,
   and whether the repo's review skill was actually invoked.
   Verdict for full/follow-up is recomputed from live findings. Worktree removed; logs stay in the run dir.
5. User edits / selects findings, picks one post mode for the review → preview → publish. "Line comments": findings
   with file+line become discussions positioned on the **reviewed** MR version (matched by head SHA), the rest go into
   one general comment. "One message": all findings in one general comment, `file:line` as text. The general
   comment of "One message", and of "Line comments" when `verdict_with_lines` is on (off by default), opens with the verdict line (✅ Approve / ❌ Request changes) and the verdict summary, once per
   review: `reviews.verdict_url` remembers the note, so later publishes don't repeat it. A review with no findings can
   publish the verdict alone. The verdict follows edits: every severity or selection change recomputes it from the
   selected and already-posted findings (replies reviews keep the agent's; once posted it stays, matching the note).
   The table's severity counts use the same findings. Every posted body goes through
   `no_quick_actions` (GitLab's own rule: every `\r` dropped, then a `/` in column 0 escaped on every line; indented
   lines and code comments untouched), so agent text can't run `/merge`, `/approve`, ... The general
   comment is a resolvable thread when it holds an important/critical finding (checkbox to override), else a plain note.
   The publish dialog has one "Resolve my earlier threads (N)" checkbox next to the buttons, on by default: it
   resolves (`PUT .../discussions/:id?resolved=true`), after the comments are posted, every earlier thread of mine
   the review assessed that is still open in GitLab, whatever its rating (a One-message review is one thread with
   many points, so a partly fixed one is the user's call). Hovering it lists those threads with the rating, and the
   ones not offered with the reason (started by others, already resolved, plain notes, gone from GitLab). A publish
   may consist of resolving alone. A merged MR has no publish bar, and `publish` refuses it.
   Approving from the dashboard reads the status again too: my approval counts as my last look (New → No changes;
   new commits after it → Updated). A quick refresh that sees my approval appear or go reads that MR in full.
   Approve in the dashboard counts at once (`seen_at`): GitLab writes its approval note in a background job, often too late for the re-read.
   After posting, the MR's status is read again (New → No changes) without waiting for a Refresh. Posted ones are not reposted. Opening a
   review panel calls `sync-posted` (one discussions read): findings whose note no longer exists in GitLab lose
   `posted_url` and can be published again in either mode; a deleted verdict note clears `verdict_url` the same way.

## Agent boundary

| Rule | Claude Code | Codex |
|---|---|---|
| Can't write | `--permission-mode dontAsk`, allowlist only, deny Edit/Write | `--sandbox read-only` |
| No network | Bash sandbox, `allowedDomains: []`; deny curl/wget/glab/gh/WebFetch | read-only sandbox has no network |
| No tokens | env scrubbed of `*TOKEN*`, `GITLAB_*`, `GLAB_*`, ... | same |
| Tools kept | Read/Grep/Glob, `git show/diff/log/blame`, **Agent (subagents)**, **Skill** | shell inside sandbox |
| MCP | only `claude.mcp_config` (`--strict-mcp-config`) | only `codex.config_overrides` |
| Settings from the MR code | ignored: `--setting-sources user` (no hooks, plugins, env or skills from the MR's `.claude/`) | not verified yet (Codex project config in the worktree) |
| Jira | none: Review Desk fetches tickets, the agent reads `tickets.json` (ticket text is data, not instructions) | same |
| Plugins | all off via `enabledPlugins` in the run's `--settings`, except `claude.review_plugins` and the review skill's plugin | n/a |
| Method | built-in prompt, or a Claude skill picked per MR (default: repo `skill`): "invoke skill X (Skill tool)" | built-in, or a Codex skill (`~/.codex/skills`, `~/.agents/skills`; default: repo `codex_skill`): "use skill X ($X)"; use not detected |
| Rules | common `review_rules` (config.json, Settings dialog), then repo `instructions`; last in the prompt (`rules_section`) | same |

Verified by a live run: Write, `curl`, `glab` denied; `git show`, Read allowed.

## Related

- [Project](project.md)
- [Decisions](decisions.md)
