# Security policy

Review Desk handles GitLab and Jira tokens and runs AI agents over code you did not write, so security reports are
welcome.

## Reporting a vulnerability

Please report privately through
[GitHub security advisories](https://github.com/NikyParfenov/review-desk/security/advisories/new), not in a public
issue. Include steps to reproduce and the version or commit.

## In scope

- A token leaving the Keychain: into the database, logs, prompts, the agent's environment, API responses, or a request
  to another host
- The review agent writing files, reaching the network, or posting to GitLab or Jira
- Code or config in a reviewed MR (for example its `.claude/` folder) running outside the agent sandbox
- Another website or local process driving the local API

## Out of scope

- Flaws in Claude Code, Codex, GitLab or Jira themselves
- Review quality: a missed bug or a wrong finding
