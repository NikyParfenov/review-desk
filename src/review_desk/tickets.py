"""Which Jira tickets an MR is about, and fetching them for the review agent."""
import re

import httpx
import keyring

from . import keychain
from .providers.jira import Jira, JiraError, jira_base

# not \b: "_" is a word character, and branches like feature/ABC-12_export are common
KEY = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]+-\d+)(?!\d)")
MAX_TICKETS = 3


def find_keys(texts: list[str], projects: list[str]) -> list[str]:
    """Ticket keys in order of first appearance (branch, title, commits), at most MAX_TICKETS.
    With project keys given, only those projects count; otherwise every look-alike is a candidate."""
    allowed = {p.strip().upper() for p in projects if p.strip()}
    out: list[str] = []
    for text in texts:
        for m in KEY.finditer(text or ""):
            key = m.group(1).upper()
            if key in out or (allowed and key.split("-")[0] not in allowed):
                continue
            if not allowed and not m.group(1).split("-")[0].isupper():
                continue  # without a project filter, only upper-case keys: "fix-12" in a branch is not a ticket
            out.append(key)
            if len(out) == MAX_TICKETS:
                return out
    return out


async def lookup_tickets(repo: dict, texts: list[str], transport: httpx.AsyncBaseTransport | None = None
                         ) -> tuple[list[dict], dict]:
    """(tickets for the agent, what happened for the panel). Never raises: a review must not fail because of Jira."""
    info = {"configured": bool(repo.get("jira_url")), "found": [], "fetched": [], "errors": {}}
    if not info["configured"]:
        return [], info
    projects = [p for p in (repo.get("jira_keys") or "").split(",") if p.strip()]
    info["found"] = keys = find_keys(texts, projects)
    if not keys:
        return [], info
    base, email = jira_base(repo["jira_url"]), (repo.get("jira_email") or "").strip()
    try:
        token = keychain.get_jira_token(base, email) if email else None
    except keyring.errors.KeyringError as e:
        info["errors"]["jira"] = f"Keychain: {e}"
        return [], info
    if not token:
        info["errors"]["jira"] = "no Jira token"
        return [], info
    tickets = []
    try:
        jira = Jira(base, email, token, transport=transport)
    except Exception as e:  # never raises, see the docstring
        info["errors"]["jira"] = f"{type(e).__name__}: {e}"
        return [], info
    try:
        for key in keys:
            try:
                t = await jira.issue(key)
            except JiraError as e:
                if e.status == 404 and not projects:
                    continue  # a look-alike such as UTF-8: no project filter, so not every match is a ticket
                info["errors"][key] = str(e)
                continue
            except Exception as e:  # last resort: a bug here must not cost the review
                info["errors"][key] = f"{key}: {type(e).__name__}: {e}"
                continue
            tickets.append(t)
            info["fetched"].append({k: t[k] for k in ("key", "url", "summary", "status")})
    finally:
        await jira.close()
    return tickets, info
