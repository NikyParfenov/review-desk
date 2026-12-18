# Review Desk

![CI](https://github.com/NikyParfenov/review-desk/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

A local dashboard for GitLab merge requests where you are a reviewer. It lists your MRs across repositories, runs a
review agent (Claude Code or Codex, on your own subscription) per MR, and lets you pick, edit and route each finding.
Nothing is posted or approved until you click.

> **Status: v0.1-alpha.** Used daily on macOS with GitLab and Jira Cloud. Other platforms and providers are untested.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.png">
  <img alt="Review Desk: merge requests across repositories with status, approvals, AI verdict and comment counts" src="docs/images/overview-light.png">
</picture>

## Why

AI review bots that post straight into the MR are noisy: every guess becomes a comment the author has to answer.
Review Desk keeps a human between the agent and the MR:

- **You choose what is said.** Findings arrive as a list; you select, edit, merge them into one comment or post them
  inline on the right line.
- **It knows where the review stands.** First review, follow-up after new pushes (only what changed since your last
  review), replies to your open threads, or nothing to do.
- **The agent can only read.** It runs in a throwaway worktree with no write access, no network and no tokens.
  Everything that talks to GitLab or Jira is plain Python in Review Desk.
- **Optional Jira check.** Tickets found in the branch name, title or commits are fetched and the diff is checked
  against them: done / missing / beyond the ticket.

## Screenshots

All data in the screenshots is synthetic.

**Review panel.** The MR description, the size of the change, the verdict with its summary and the architecture notes.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-panel-dark.png">
  <img alt="Review panel with the MR description, diff stats, verdict and architecture notes" src="docs/images/review-panel-light.png">
</picture>

**Findings.** Select, re-grade and edit each one before anything is posted. Findings the agent dropped after
verification stay one click away.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-findings-dark.png">
  <img alt="Findings with severity, file and line, editable text and a list of dropped findings" src="docs/images/review-findings-light.png">
</picture>

**Publish.** A preview of exactly what goes to GitLab: line comments, or one message that opens with the verdict.
With line comments the verdict is posted too if you switch it on in ⚙ Settings. The general comment is posted as a
resolvable thread when it carries an important or critical finding. Each of your open threads
from earlier rounds has its own Resolve tick under "My earlier comments" in the review (fixed and answered start
ticked); publishing resolves the ticked ones in the same step. Merged MRs have nothing to publish.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/publish-dialog-dark.png">
  <img alt="Publish dialog with line comments, the general comment and the thread option" src="docs/images/publish-dialog-light.png">
</picture>

## Requirements

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- `git`
- At least one agent CLI: [Claude Code](https://docs.claude.com/en/docs/claude-code) (`claude`, logged in) or
  [Codex](https://github.com/openai/codex) (`codex login`). Missing ones are hidden in the UI.
- A GitLab personal access token per repository (see below)
- macOS for the Keychain. Other systems may work through [keyring](https://pypi.org/project/keyring/) backends, untested.

## Run

```bash
git clone https://github.com/NikyParfenov/review-desk.git
cd review-desk
uv sync
uv run review-desk            # http://127.0.0.1:8765
```

The server listens on 127.0.0.1 only and rejects requests with a foreign `Host` or `Origin`.

## Add a repository

"+ Repository" in the UI:

| Field | Example |
|---|---|
| GitLab URL | `https://gitlab.example.com` |
| Project path | `group/backend` |
| Git URL | empty = https with the token; or your ssh URL |
| Only my reviews | MRs where you are a reviewer; on by default. Off = every open MR of the project, the others in their own "Not a reviewer" section; "Review all" skips them. Also in the repo header |
| Token | separate personal access token: `api` (comments, approve) + `read_repository` (https clone). Stored in the Keychain |
| Review rules | repo-specific instructions appended to the prompt (ticket format, out-of-scope repos); they win over the common rules (see [Review rules](#review-rules)) |
| Jira (optional) | Jira Cloud URL, email, API token (Keychain, shared per site+email), project keys. Tickets found in the branch, title or commits (up to 3) are checked: done / missing / beyond the ticket |
| Review method (per agent) | Built-in, or a skill, set separately for Claude (its plugins, `~/.claude/skills`) and Codex (`~/.codex/skills`, `~/.agents/skills`). Lists show descriptions; "Other…" takes any name. The repo header has the default agent and method too (saved at once); each MR row has its own selects for one run |

## Review rules

Every review starts from built-in rules: how findings are verified, what counts as critical / important / minor, when
the architecture is judged. Your own go on top, in three places that work together:

| Where | Use it for | Example |
|---|---|---|
| **All repositories**: ⚙ Settings → Review rules, under the built-in rules | your habits in every project | "write comments in Russian" (English is the default), "don't report style" |
| **One repository**: ⚙ → "Review rules for this repo" | what is special about the project | "migrations need a rollback", "ignore `generated/`" |
| **A skill**: picked in the MR row or the repo header | a whole review method: what to check and in which order | a security review, a quick review |

Repository rules win over the common ones, and both win over the skill and the built-in rules. None of them changes the
output format or the read-only limits. This order is an instruction to the agent, not something the code enforces.

Rules apply to every review, for Claude and Codex; a skill is chosen per run, and each agent has its own. To write one,
add `~/.claude/skills/<name>/SKILL.md` or `~/.codex/skills/<name>/SKILL.md` and reload the page. Claude never uses skills
from the reviewed code: an MR must not steer its own review.

"Prompt" in the review panel shows exactly what the agent of that run was told.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-rules-dark.png">
  <img alt="Settings, the Review rules tab: the built-in rules, read-only, and your own rules below" src="docs/images/review-rules-light.png">
</picture>

## Settings

`~/.review-desk/config.json` (created on first run): `concurrency` (parallel agent runs, default 5; also in ⚙ Settings),
`auto_refresh_min` (re-read GitLab every 5 / 15 / 30 minutes while the dashboard tab is visible, default 15, 0 = off;
also in ⚙ Settings; only changed MRs are read in full and no review is started), `run_timeout_sec`,
`review_rules` (your common rules; edited in ⚙ Settings, see [Review rules](#review-rules)),
`signature` (closes every general comment, also in ⚙ Settings; shown before publishing, empty = none),
`verdict_with_lines` (line comments also post the verdict and summary; off by default, also in ⚙ Settings),
`default_backend`, per-backend `model`, Claude `mcp_config` / `extra_allowed_tools` / `allowed_domains` /
`review_plugins`, Codex `config_overrides`.

Agent CLIs are found by themselves: on `PATH`, then in the usual install folders (`~/.local/bin`, `/opt/homebrew/bin`,
...), and for Claude also inside the Claude desktop app (its newest version). Set `claude.bin` / `codex.bin` only for
another location: a full path, `~/...` works too.

Review runs get none of your Claude Code plugins, so installing one for other work does not change reviews. Keep some
with `claude.review_plugins` (e.g. `["security-guidance"]`); the plugin of a repo's review skill is kept automatically.
The review panel shows the method used, and hovering it lists the plugins, invoked skills and tool calls. Restart the app after editing.

All data (SQLite, cache clones, run logs) lives in `~/.review-desk`; set `REVIEW_DESK_HOME` to use another folder.

## Security model

| What | Where |
|---|---|
| GitLab and Jira tokens | OS Keychain only. Never in the database, config, prompts, agent environment or API responses |
| Agent | read-only worktree, no network, secrets scrubbed from its environment, settings from the MR's own `.claude/` ignored |
| Ticket and MR text | given to the agent as data files; the prompt says they are data, not instructions |
| Posted comments | GitLab quick actions (`/merge`, `/approve`, ...) in column 0 are escaped, as GitLab detects them, so agent text can't trigger them |
| Local API | 127.0.0.1 only; writes need a matching `Origin` |

Details: [architecture](docs/agent-knowledge-base/architecture.md#agent-boundary). To report a vulnerability, see
[SECURITY.md](SECURITY.md).

## Development

```bash
uv sync
uv run pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [knowledge base](docs/agent-knowledge-base/index.md) (architecture,
decisions, glossary).

## License

[Apache-2.0](LICENSE)
