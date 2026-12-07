"""Which Jira tickets an MR is about, and fetching them for the review agent."""
import re

KEY = re.compile(r"\b([A-Za-z][A-Za-z0-9]+-\d+)\b")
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
