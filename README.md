# Review Desk

Local dashboard for merge requests where you are a reviewer. Lists MRs across repositories with their review status,
runs a review agent (Claude Code or Codex on your subscription) per MR, lets you pick, edit and route each finding
(inline on a line, or into one general comment), and publishes / approves only when you click.

## Run

```bash
cd review-desk
uv sync
uv run review-desk            # http://127.0.0.1:8765
```

Prerequisites: at least one of `claude` (logged in) or `codex` (`codex login`). Missing ones are hidden in the UI.

## Add a repository

"+ Репозиторий" in the UI:

| Field | Example |
|---|---|
| GitLab URL | `https://gitlab.example.com` |
| Project path | `group/backend` |
| Git URL | empty = https with the token; or your ssh URL |
| Token | separate personal access token: `api` (comments, approve) + `read_repository` (https clone). Stored in macOS Keychain |
| Review rules | repo-specific instructions appended to the prompt (ticket format, out-of-scope repos) |
| Jira (optional) | Jira Cloud URL, email, API token (Keychain, shared per site+email), project keys. Tickets found in the branch, title or commits (up to 3) are checked: done / missing / beyond the ticket |
| Review method (per agent) | Built-in, or a skill, set separately for Claude (its plugins, `~/.claude/skills`) and Codex (`~/.codex/skills`, `~/.agents/skills`). Lists show descriptions; "Other…" takes any name. Each MR row has its own method select that follows the row's agent |

## Settings

`~/.review-desk/config.json` (created on first run): `concurrency` (parallel agent runs; also in the header), `run_timeout_sec`,
`default_backend`, per-backend `model`, Claude `mcp_config` / `extra_allowed_tools` / `allowed_domains` /
`review_plugins`, Codex `config_overrides`.

Review runs get none of your Claude Code plugins, so installing one for other work does not change reviews. Keep some
with `claude.review_plugins` (e.g. `["security-guidance"]`); the plugin of a repo's review skill is kept automatically.
The review panel shows the method used, and hovering it lists the plugins, invoked skills and tool calls. Restart the app after editing.

## Tests

```bash
uv run pytest
```

Docs: [docs/agent-knowledge-base/index.md](docs/agent-knowledge-base/index.md)
