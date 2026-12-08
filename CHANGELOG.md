# Changelog

## 0.1.0 — 2026-12-08

Initial public release.

### Added

- Dashboard of GitLab MRs where you are a reviewer, grouped by project and repository, with status, approvals,
  conflicts and recently merged MRs
- Review modes: full, follow-up (interdiff since your last comment), replies to your threads, no-changes
- Claude Code and Codex agents, chosen per MR; parallel runs with a configurable limit
- Review method per agent: built-in prompt or a skill, per repository and per MR
- Findings you select, edit and publish as line comments or one message; approve from the dashboard
- Optional Jira Cloud ticket check: keys from branch, title and commits; done / missing / beyond the ticket
- Agent sandbox: read-only worktree, no network, no tokens, user plugins off by default, MR settings ignored
- Tokens in the OS Keychain only; local API restricted to 127.0.0.1 with Host and Origin checks
