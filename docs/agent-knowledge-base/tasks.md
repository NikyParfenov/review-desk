# Tasks

## Purpose

What is done, what is next, known debt.

## Done (2026-12-07)

- Repos CRUD, Keychain tokens, MR list with mode / approvals / review status
- Review queue with concurrency limit, Claude + Codex backends, locked-down agent runs
- Findings: select, severity, edit EN text, post as line comments or one message; approve / unapprove toggle in the Approved column (drafts need an extra confirm); preview; publish; approve / unapprove
- Tests: fake GitLab + real git origin; live Claude smoke + denial check; live Codex 0.174 smoke
- English-only UI; agent output in English unless the review rules name another language
- Missing CLIs tolerated: UI offers only installed agents, repo default falls back

## Next

| Item | Note |
|---|---|
| Show GitLab threads in the panel | threads are already in `mr_state`; only open thread ids are shown now |
| GitHub provider | same interface as `providers/gitlab.py` |
| Settings editor in UI | Settings has parallel agents, merged days, auto-refresh, common review rules and signature; the rest is `~/.review-desk/config.json` |
| Docker / compose (postponed) | agreed: Claude via `claude setup-token` → `CLAUDE_CODE_OAUTH_TOKEN` in .env; Codex `~/.codex/auth.json` mounted; GitLab tokens in a 0600 file, agents as a separate unix user; host `~/.claude/{plugins,skills,settings.json}` mounted ro at the same absolute path (install records hold host paths); git over https only; Claude sandbox needs bubblewrap+socat and `enableWeakerNestedSandbox` |
| Streaming agent progress | Claude already runs in `stream-json` (activity log); show it live; Codex `exec --json` |

## Tech debt

- Review tasks die with the server (marked failed on restart, with a finish time). Merged MRs hide such failures and show their last finished review.
- No auth on the local API: binds to 127.0.0.1, rejects foreign Host and cross-site writes (no per-launch secret).

## Related

- [Project](project.md)
- [Decisions](decisions.md)
