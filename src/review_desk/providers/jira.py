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
    """Site root: a pasted `https://x.atlassian.net/jira/...` link works as is."""
    parts = urllib.parse.urlsplit(url.strip())
    return f"{parts.scheme}://{parts.netloc}"


def _cap(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


BLOCKS = {"paragraph", "heading", "codeBlock", "blockquote", "rule", "panel", "mediaSingle", "table", "tableRow"}


def adf_to_text(node) -> str:
    """Atlassian Document Format -> plain text: one line per block, list items as "- "."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    lines: list[str] = []

    def inline(n) -> str:
        t = n.get("type")
        if t == "text":
            return n.get("text", "")
        if t in ("mention", "emoji", "status", "date", "inlineCard"):
            a = n.get("attrs") or {}
            return a.get("text") or a.get("shortName") or a.get("url") or ""
        if t == "hardBreak":
            return "\n"
        return "".join(inline(c) for c in n.get("content") or [])

    def walk(n, prefix=""):
        t = n.get("type")
        if t == "listItem":
            children = n.get("content") or []
            for i, c in enumerate(children):
                walk(c, prefix + ("- " if i == 0 else "  "))
        elif t in BLOCKS:
            if any(c.get("type") in BLOCKS or c.get("type", "").endswith("List") for c in n.get("content") or []):
                for c in n.get("content") or []:
                    walk(c, prefix)
            else:
                lines.append(prefix + inline(n))
        else:  # doc, lists and anything unknown: descend
            for c in n.get("content") or []:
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
        if r.status_code >= 400:
            raise JiraError(f"{key}: {r.status_code} from Jira: {r.text[:200]}", r.status_code)
        f = r.json().get("fields") or {}
        parent = f.get("parent") or {}
        comments = ((f.get("comment") or {}).get("comments") or [])[-LAST_COMMENTS:]
        return {
            "key": key, "url": f"{self.base}/browse/{key}", "summary": f.get("summary") or "",
            "type": (f.get("issuetype") or {}).get("name", ""), "status": (f.get("status") or {}).get("name", ""),
            "parent": f"{parent['key']} {(parent.get('fields') or {}).get('summary', '')}".strip() if parent else "",
            "description": _cap(adf_to_text(f.get("description")), MAX_DESCRIPTION),
            "comments": [f"{(c.get('author') or {}).get('displayName', '?')}: "
                         f"{_cap(adf_to_text(c.get('body')), MAX_COMMENT)}" for c in comments],
        }
