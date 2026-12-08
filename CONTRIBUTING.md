# Contributing

## Dev setup

```bash
git clone https://github.com/NikyParfenov/review-desk.git
cd review-desk
uv sync
```

## Run tests

```bash
uv run pytest
```

Tests never touch GitLab, Jira, the agent CLIs or your Keychain: HTTP goes through `httpx.MockTransport`, agents are
faked, and Keychain access is patched.

## Run against a separate data folder

```bash
REVIEW_DESK_HOME=/tmp/review-desk-dev uv run review-desk --port 8766
```

Your real `~/.review-desk` and its Keychain entries stay untouched.

## Before you change code

Read the [knowledge base](docs/agent-knowledge-base/index.md): architecture, the agent boundary and the decision log.
Record a new design decision in [decisions.md](docs/agent-knowledge-base/decisions.md).

## Design principles

- **The agent only reads.** Anything that writes to GitLab or calls Jira is Python in Review Desk, never the agent.
- **Tokens stay in the Keychain.** Never in the database, config, prompts, agent environment, logs or API responses,
  and never sent to a host other than their own.
- **A human publishes.** Nothing is posted or approved without a click.
- **External text is data.** MR descriptions, comments and tickets go to the agent as files, not as instructions.
- **A failing integration does not fail the review.** Jira errors are recorded and shown, the review still runs.
- **No real names in code, docs or tests.** Use `example.com`, `x.atlassian.net`, `ABC-1`.
