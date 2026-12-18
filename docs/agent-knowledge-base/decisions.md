# Decisions

## Purpose

ADR log. Append, never rewrite.

## 2026-12-07

Decision: Agents run as CLI subprocesses (`claude -p`, `codex exec`) with a JSON Schema for the output.

Reason: both work on subscription login; one integration shape for both; SDKs differ per vendor.

Consequences: no in-process tools; data reaches the agent as files in its worktree. Parallelism across MRs is
done by the app (semaphore); subagents inside one run stay enabled.

## 2026-12-07

Decision: Keep skills, plugins and subagents for the review agent; restrict by allowlist + sandbox + no tokens
instead of disabling all tools.

Reason: user wants to evolve reviews with skills/plugins; the real risks are a write token on the machine, prompt
injection from MR content, and MCP servers with outbound channels.

Consequences: MCP servers for reviews are opt-in via config; write token lives only in Keychain and only
`providers/gitlab.py` uses it.

## 2026-12-07

Decision: GitLab via REST + personal token (scope `api`), not `glab`.

Reason: per-repo tokens and hosts, no dependency on global CLI auth that agents could also use.

Consequences: token per repo in Keychain; https clones use it through `GIT_CONFIG_*` env, never argv/disk.

## 2026-12-07

Decision: Inline comments are positioned on the MR version that was reviewed (by head SHA), not the latest.

Reason: the author may push between review and publish; line numbers belong to the reviewed version.

Consequences: if GitLab rejects a position, the finding shows the error and can be re-sent with "One message".

## 2026-12-07

Decision: Either CLI may be absent; detect with `which` at request time.

Reason: the tool runs on several machines, not all have both `claude` and `codex`.

Consequences: UI shows only installed agents; a repo default that is missing falls back to an installed one;
an explicit choice of a missing CLI is an error. Codex runs with `--ephemeral` so reviews don't fill its history.

## 2026-12-07

Decision: UI and agent output are English only (schema fields `summary`, `architecture`, `body`, `drop_reason`,
`comment`), replacing the RU+EN pair inherited from the skill.

Reason: user preference; one language removes the duplicate body and the RU/EN drift.

Consequences: old reviews in SQLite keep `*_ru` / `*_en` keys; the UI falls back to them. `findings.body_en` holds the
comment text, `findings.body_ru` is a legacy column.

Since 2026-12-18 English is only the default for agent output: the reviewer's rules may ask for another language. The UI
stays English.

## One post mode per review, no verdict in the comment

Decision: publishing has two modes for the whole review, "Line comments" and "One message" (`mode=inline|single`).
The per-finding inline/general toggle and the "include verdict and summary" checkbox are gone; the posted text is
the findings only (the preview stays editable for anything extra).

Reason: the user wanted exactly these two choices; per-finding routing and the verdict line were noise.

Consequences: `findings.post_mode` is a legacy column. A line comment GitLab rejects is retried by switching to
"One message".

Since then the verdict and summary came back to the general comment. Since 2026-12-18 "Line comments" posts them only
with the setting `verdict_with_lines` (off by default); "One message" always does.

## Keychain accounts are per data folder

Decision: the default `~/.review-desk` keeps the account `repo:<id>`; any other `REVIEW_DESK_HOME` uses
`<home>:repo:<id>`.

Reason: repo ids restart at 1 in every data folder, so a demo or test home could read the real token for `repo:1` and
send it to its own (different) GitLab host.

Consequences: a non-default home needs its tokens entered again.

## Review method: built-in by default, a skill only when chosen

Decision: review runs disable every Claude Code plugin of the user (`enabledPlugins` overrides in the run's
`--settings`), except `claude.review_plugins` and the plugin of the repo's "Review skill". With no skill the built-in
prompt is the whole method; with a skill the prompt tells the agent to invoke it and keeps our rules and output format.

Reason: the agent used to see every installed plugin and their hooks (e.g. superpowers' SessionStart hook), so a review
depended on what was installed for other work, and nobody could say which skill was used.

Claude and Codex have different skills, so the repo keeps one default per agent (`skill`, `codex_skill`), and an MR
row's method list follows the row's agent.

Consequences: verified on Claude Code 2.1.191 that `--settings` `enabledPlugins: false` removes the plugin, its skills
and its hooks for that run only. Built-in Claude Code skills stay. Skills that fetch or post to GitHub/GitLab
themselves fail (no network). Codex gets the same text, but its skill use is not detected.

## Claude ignores settings inside the reviewed code

Decision: Claude review runs pass `--setting-sources user`, so `.claude/settings*.json` from the MR's code is never
loaded.

Reason: the agent runs inside the MR's checkout. Verified on Claude Code 2.1.191: a `SessionStart` hook in the MR's
`.claude/settings.json` ran in `-p` mode. Hooks run outside the sandbox as this user, with network and Keychain
access, so any MR author could read GitLab tokens or send code out.

Consequences: skills in the MR's `.claude/skills` are not loaded either (the MR author controls them too). Repo
conventions go into the repo's "Review rules" or a personal skill instead.

## Local API accepts only local hosts and same-origin writes

Decision: a middleware in `app.py` returns 403 unless the `Host` is `127.0.0.1` or `localhost`. For
POST/PUT/PATCH/DELETE it also returns 403 when an `Origin` header is present and differs from the Host. Requests
without Origin (curl, tests) pass.

Reason: binding to 127.0.0.1 does not stop web pages. With DNS rebinding a page could read the API and change a repo's
GitLab URL, so the next refresh sends the token to the attacker. A plain cross-site form could also approve an MR (CSRF).

Consequences: open the UI as `http://127.0.0.1:<port>` or `http://localhost:<port>`. Other names (a LAN IP, a custom
hosts entry) get 403.

## Tickets are fetched by Review Desk, not the agent

Decision: optional Jira Cloud settings per repo (URL, email, project keys; API token in Keychain as
`jira:<site>:<email>`). Before the agent runs, `tickets.py` finds up to 3 keys in the branch, title and commit
subjects, fetches them read-only, and writes `tickets.json`. The agent returns a `tickets` check per ticket.

Reason: the agent must not reach external systems or hold tokens. An Atlassian MCP server for the agent was rejected
for that reason. Per-repo settings beat a global Jira list while there is one Jira, and the shared Keychain entry
avoids entering the token twice.

Consequences: Jira Cloud only. Without project keys, look-alikes such as `UTF-8` cost one 404 each and are dropped
silently. With project keys, a 404 is shown (likely a typo). Ticket blocks for keys the agent was not given are
dropped.

## The prompt is extended with rules, not edited

Decision: the user changes a review with layers: method (built-in or a skill), common rules for all repositories,
repository rules (they win over the common ones). The frame in `prompt.py` is not editable. Rules win over the frame on
focus, severity, architecture depth, tone and language, never on the output format, scope or limits.

Reason: code depends on the frame: severity gives the verdict, thread statuses give the Resolve ticks, file/line give line
comments. An edited copy of the prompt would also fall behind new versions. A whole own method is a skill.

Consequences: without rules the prompt has no rules section. `GET /api/reviews/{id}/prompt` shows `prompt.md` of a run, so
the user can see the result of all layers. The order of the layers is only asked for in the prompt, not enforced.

## Related

- [Architecture](architecture.md)
- [Project](project.md)
