# Changelog

## 0.1.0 — 2026-12-18

Initial public release.

### Added

- Dashboard of GitLab MRs where you are a reviewer, grouped by project and repository, with status, approvals,
  conflicts and recently merged MRs (in a section that folds)
- Per repository: only the MRs where you are a reviewer (default), or every open MR, the others in their own
  “Not a reviewer” section that folds and that “Review all” skips; switched in the repo header or settings
- A refresh you start, or that runs when the page opens or you come back to the tab, shows in the middle of the page until it ends: which repository, how many MRs are read
- Review modes: full, follow-up (interdiff since your last comment), replies to your threads, no-changes
- Claude Code and Codex agents, chosen per MR; parallel runs with a configurable limit
- Review method per agent: built-in prompt or a skill, per repository and per MR
- Your own review rules: common ones for all repositories (Settings) and per repository; they decide
  focus, severity, architecture depth, tone and language, never the output format
- Prompt in the review panel: exactly what the agent of that run was told
- Settings for all repositories in one dialog: parallel agents, merged MRs, auto-refresh, review rules, signature
- Signature under the general comment, as in an email; it can be cut before publishing
- Findings you select, edit and publish as line comments or one message; approve from the dashboard
- One message numbers the findings (1, 2, 3 across severities); lists and code inside a finding stay nested under its number
- Binary verdict (approve / request changes) that follows your edits; One message opens with it and its
  summary, once per review, and can go out alone when there are no findings; with line comments it is posted only if
  switched on in Settings
- General comment as a resolvable thread when it carries an important or critical finding, with a switch
- Publishing also resolves your open threads from earlier rounds: each has its own Resolve tick in the review panel
  (fixed and answered start ticked); merged MRs have nothing to publish
- Your approval counts as your last look: an MR approved without comments shows No changes, not New
- A narrow Checks column next to Status: merge conflicts or a needed rebase, then the pipeline of the current commit
  (passed, failed, running or stopped) (re-read on every refresh, quick ones too)
- "↩ N · ✓ N" next to the comment counts: your open threads still waiting for the author, and those the review found
  fixed that wait for you to resolve them, listed on hover
- A Waiting verdict turns into Approve, Changes or No changes once you resolve the threads it waited on, or the MR is merged
- Hover an MR title: the full title, the size of the change (files, + and − lines) and how the description starts
- One Date column (created, or merged for merged MRs) and narrower columns: more room for MR titles
- Line comments on unchanged lines post: GitLab needs both old and new line numbers there (it answered 400 "line_code can't be blank")
- Agent CLIs found off PATH too: usual install folders and Claude bundled with the desktop app; `~` in `bin` works
- GitLab quick actions in posted text are escaped
- Auto-refresh while the dashboard tab is visible (off / 5 / 15 / 30 min, default 15): only changed MRs are re-read
  in full; each repo shows when it was last read
- Optional Jira Cloud ticket check: keys from branch, title and commits; done / missing / beyond the ticket
- Agent sandbox: read-only worktree, no network, no tokens, user plugins off by default, MR settings ignored
- Tokens in the OS Keychain only; local API restricted to 127.0.0.1 with Host and Origin checks
