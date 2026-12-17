# Project

## Purpose

Replace a per-repo review skill + helper script with one local tool: register any number of
repositories, see every open MR where I am a reviewer with its status, run reviews in parallel with Claude Code or
Codex (subscription login), choose which findings to publish and how (inline on a line or one general comment), approve.

## Goals / non-goals

| Goals | Non-goals |
|---|---|
| Many repos, grouped by project | Multi-user / hosted service |
| Agent never posts, approves or reaches GitLab | Auto-publishing without a click |
| Parallel reviews (N processes) + subagents inside | Replacing the human verdict |
| Inline and general comments, editable before posting | GitHub (planned, see [Tasks](tasks.md)) |

## Stack

Python 3.12, FastAPI + uvicorn, httpx, SQLite, `keyring` (macOS Keychain), vanilla JS UI (no build), `uv`.

## Commands

| Command | What |
|---|---|
| `uv run review-desk [--port 8765]` | start the app on 127.0.0.1 |
| `uv run pytest` | tests (fake GitLab + local git origin, no network) |
| `REVIEW_DESK_HOME=/tmp/x uv run review-desk` | run against a separate data dir |

## Layout

```text
src/review_desk/
  app.py          FastAPI routes + entry point
  service.py      use cases: refresh, review queue, publish, approve
  state.py        MR review state + mode (port of mr_state.py)
  gitcache.py     bare cache clone per repo, worktrees for agents
  providers/gitlab.py   the only GitLab client (reads + writes)
  agents/         prompt.py (prompt + context files), runner.py (claude/codex CLI), schema.py (output contract)
  store.py        SQLite; one connection shared by threads: rows are read under its lock (`_q`)
  keychain.py     tokens in OS keychain
  config.py       paths, ~/.review-desk/config.json
  static/         UI
tests/test_flow.py
```

## Related

- [Architecture](architecture.md)
- [Decisions](decisions.md)
