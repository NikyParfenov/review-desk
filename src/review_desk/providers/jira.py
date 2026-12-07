"""Jira Cloud client (REST v3, read-only). Only Review Desk calls it; the review agent gets the result as a file."""
import urllib.parse

import httpx

FIELDS = "summary,issuetype,status,description,parent,comment"
MAX_DESCRIPTION = 20000
MAX_COMMENT = 2000
LAST_COMMENTS = 10


class JiraError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def jira_base(url: str) -> str:
    """Site root of a stored or pasted URL: `https://X.atlassian.net/jira/...` -> `https://x.atlassian.net`."""
    url = url.strip()
    parts = urllib.parse.urlsplit(url if "://" in url else f"https://{url}")
    return f"{parts.scheme}://{parts.netloc.lower()}"


def normalize_jira_url(url: str) -> str:
    """What the repo stores (and the Keychain account is named after): one canonical https site, or ''.
    Raises ValueError for anything else: the token must never go over plain http."""
    if not url.strip():
        return ""
    base = jira_base(url)
    scheme, _, host = base.partition("://")
    if scheme != "https" or not host:
        raise ValueError(f"Jira URL must be an https site, e.g. https://your-site.atlassian.net (got {url.strip()!r})")
    return base


def _cap(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


INLINE = {"text", "mention", "emoji", "status", "date", "inlineCard", "hardBreak"}
ITEMS = {"listItem", "taskItem", "decisionItem"}


def adf_to_text(node) -> str:
    """Atlassian Document Format -> plain text: one line per block; list, task and decision items as "- ",
    "- [ ] " / "- [x] "; table rows as "a | b"; cards as their URL. Unknown or malformed nodes are skipped."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    lines: list[str] = []

    def kids(n) -> list[dict]:
        content = n.get("content")
        return [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []

    def inline(n) -> str:
        t = n.get("type")
        if t == "text":
            return n["text"] if isinstance(n.get("text"), str) else ""
        if t == "hardBreak":
            return "\n"
        if t in INLINE:
            a = n.get("attrs") or {}
            return str(a.get("text") or a.get("shortName") or a.get("url") or "")
        return "".join(inline(c) for c in kids(n))

    def all_inline(children) -> bool:
        return bool(children) and all(c.get("type") in INLINE for c in children)

    def walk(n, prefix=""):
        t, children = n.get("type"), kids(n)
        if t in ITEMS:
            mark = "- "
            if t == "taskItem":
                mark = "- [x] " if (n.get("attrs") or {}).get("state") == "DONE" else "- [ ] "
            if all_inline(children):
                lines.append(prefix + mark + inline(n))
                return
            for i, c in enumerate(children):
                walk(c, prefix + (mark if i == 0 else " " * len(mark)))
        elif t == "tableRow":
            cells = [" ".join(adf_to_text(c).split()) for c in children]
            lines.append(prefix + " | ".join(cells))
        elif t in ("blockCard", "embedCard"):
            url = (n.get("attrs") or {}).get("url")
            if url:
                lines.append(prefix + str(url))
        elif all_inline(children):
            lines.append(prefix + inline(n))
        else:  # doc, lists, panels, tables, anything unknown: descend
            for c in children:
                walk(c, prefix)

    walk(node)
    return "\n".join(line.rstrip() for line in lines).strip()


class Jira:
    def __init__(self, base_url: str, email: str, token: str, transport: httpx.AsyncBaseTransport | None = None):
        self.base = jira_base(base_url)
        self.http = httpx.AsyncClient(base_url=f"{self.base}/rest/api/3/", auth=(email, token), timeout=30,
                                      transport=transport, headers={"Accept": "application/json"})

    async def close(self):
        await self.http.aclose()

    async def issue(self, key: str) -> dict:
        try:
            r = await self.http.get(f"issue/{urllib.parse.quote(key)}", params={"fields": FIELDS})
        except httpx.HTTPError as e:
            raise JiraError(f"{key}: {type(e).__name__}: {e}") from e
        if 300 <= r.status_code < 400:  # e.g. http -> https, or a renamed site: not followed with credentials
            raise JiraError(f"{key}: Jira redirected ({r.status_code}) to {r.headers.get('location', '?')}: "
                            f"check the Jira URL", r.status_code)
        if not 200 <= r.status_code < 300:
            raise JiraError(f"{key}: {r.status_code} from Jira: {r.text[:200]}", r.status_code)
        try:
            return self._ticket(key, r.json())
        except (ValueError, AttributeError, TypeError, KeyError) as e:  # a login page, a proxy, odd JSON
            raise JiraError(f"{key}: unexpected response from Jira ({type(e).__name__}): "
                            f"{r.text[:120]!r}", r.status_code) from e

    def _ticket(self, key: str, data: dict) -> dict:
        f = data.get("fields") or {}
        parent = f.get("parent") or {}
        comments = ((f.get("comment") or {}).get("comments") or [])[-LAST_COMMENTS:]
        return {
            "key": key, "url": f"{self.base}/browse/{key}", "summary": str(f.get("summary") or ""),
            "type": str((f.get("issuetype") or {}).get("name", "")),
            "status": str((f.get("status") or {}).get("name", "")),
            "parent": f"{parent.get('key', '')} {(parent.get('fields') or {}).get('summary', '')}".strip(),
            "description": _cap(adf_to_text(f.get("description")), MAX_DESCRIPTION),
            "comments": [f"{(c.get('author') or {}).get('displayName', '?')}: "
                         f"{_cap(adf_to_text(c.get('body')), MAX_COMMENT)}" for c in comments if isinstance(c, dict)],
        }
