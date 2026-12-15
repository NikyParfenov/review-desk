"""GitLab REST client. The only code that talks to GitLab; reads and writes both go through here."""
import base64
import re
import urllib.parse
from typing import Any

import httpx


class GitLabError(Exception):
    pass


def no_quick_actions(body: str) -> str:
    """Escape a '/' in column 0 of every line, so agent-written text can't act as a GitLab quick action (/merge,
    /approve, /close...). That is GitLab's own rule (lib/gitlab/quick_actions/extractor.rb: `^/`, after deleting
    every \\r), so \\r is dropped here too: '\\r/merge' would otherwise reach GitLab as '/merge'. Indented lines (code
    comments, suggestions) stay as written; a column-0 '/' inside a code block shows as '\\/'."""
    return "\n".join(re.sub(r"^/", r"\\/", line) for line in body.replace("\r", "").split("\n"))


class GitLab:
    def __init__(self, base_url: str, project_path: str, token: str, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.project_path = project_path
        self.token = token
        self.pid = urllib.parse.quote(project_path, safe="")
        self.http = httpx.AsyncClient(
            base_url=f"{self.base_url}/api/v4/", headers={"PRIVATE-TOKEN": token}, timeout=60, transport=transport)

    async def close(self):
        await self.http.aclose()

    async def _req(self, method: str, path: str, **kw) -> Any:
        r = await self.http.request(method, path, **kw)
        if r.status_code >= 400:
            raise GitLabError(f"{method} {path} -> {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else None

    async def _get_all(self, path: str, params: dict | None = None) -> list:
        out, page = [], 1
        while True:
            data = await self._req("GET", path, params={**(params or {}), "per_page": 100, "page": page})
            out.extend(data)
            if len(data) < 100:
                return out
            page += 1

    def _mr(self, iid: int) -> str:
        return f"projects/{self.pid}/merge_requests/{iid}"

    # reads
    async def me(self) -> str:
        return (await self._req("GET", "user"))["username"]

    async def open_mrs(self, reviewer: str | None) -> list[dict]:
        """Open MRs with this reviewer; None = every open MR of the project."""
        return await self._get_all(f"projects/{self.pid}/merge_requests",
                                   # recheck: GitLab re-checks conflicts of listed MRs in the background, so
                                   # the next refresh sees them (needs Developer access; ignored otherwise)
                                   {"state": "opened", "with_merge_status_recheck": "true",
                                    **({"reviewer_username": reviewer} if reviewer else {})})

    async def merged_mrs(self, username: str, since: str) -> list[dict]:
        """Merged MRs I review, touched since `since` (ISO 8601). Caller filters by merged_at."""
        return await self._get_all(f"projects/{self.pid}/merge_requests",
                                   {"state": "merged", "reviewer_username": username, "updated_after": since})

    async def mr(self, iid: int) -> dict:
        return await self._req("GET", self._mr(iid))

    async def versions(self, iid: int) -> list[dict]:
        """Newest first."""
        return await self._get_all(f"{self._mr(iid)}/versions")

    async def discussions(self, iid: int) -> list[dict]:
        return await self._get_all(f"{self._mr(iid)}/discussions")

    async def pipelines(self, iid: int) -> list[dict]:
        """The MR's latest pipelines, newest first (one page is enough: only the newest matter)."""
        return await self._req("GET", f"{self._mr(iid)}/pipelines", params={"per_page": 20})

    async def approvals(self, iid: int) -> dict:
        return await self._req("GET", f"{self._mr(iid)}/approvals")

    # writes: called only from Service.publish / the approve endpoint, after the user clicked. Every comment body goes
    # through no_quick_actions: GitLab runs /merge, /approve, ... found at a line start in notes made through the API.
    async def post_inline(self, iid: int, body: str, version: dict, file: str, lines: dict,
                          old_path: str | None = None) -> str:
        """lines: {"new_line": n} for an added line, {"old_line": n} for a removed one, both for any other line."""
        position = {
            "position_type": "text",
            "base_sha": version["base_commit_sha"],
            "start_sha": version["start_commit_sha"],
            "head_sha": version["head_commit_sha"],
            "new_path": file,
            "old_path": old_path or file,
        }
        position.update(lines)
        d = await self._req("POST", f"{self._mr(iid)}/discussions", json={"body": no_quick_actions(body), "position": position})
        return self._note_url(iid, d["notes"][0]["id"])

    async def post_thread(self, iid: int, body: str) -> str:
        """A general comment that starts a resolvable thread (a discussion without a position)."""
        d = await self._req("POST", f"{self._mr(iid)}/discussions", json={"body": no_quick_actions(body)})
        return self._note_url(iid, d["notes"][0]["id"])

    async def post_note(self, iid: int, body: str) -> str:
        n = await self._req("POST", f"{self._mr(iid)}/notes", json={"body": no_quick_actions(body)})
        return self._note_url(iid, n["id"])

    async def resolve_thread(self, iid: int, discussion_id: str):
        await self._req("PUT", f"{self._mr(iid)}/discussions/{urllib.parse.quote(discussion_id, safe='')}",
                        params={"resolved": "true"})

    async def approve(self, iid: int, sha: str | None = None):
        await self._req("POST", f"{self._mr(iid)}/approve", json={"sha": sha} if sha else {})

    async def unapprove(self, iid: int):
        await self._req("POST", f"{self._mr(iid)}/unapprove")

    def _note_url(self, iid: int, note_id: int) -> str:
        return f"{self.base_url}/{self.project_path}/-/merge_requests/{iid}#note_{note_id}"

    # git access for the local cache clone
    def default_clone_url(self) -> str:
        return f"{self.base_url}/{self.project_path}.git"

    def git_auth_env(self, clone_url: str) -> dict:
        """Env for `git fetch` over https: header passed via GIT_CONFIG_* (never written to disk or argv)."""
        if not clone_url.startswith("http"):
            return {}  # ssh: user's own keys
        cred = base64.b64encode(f"oauth2:{self.token}".encode()).decode()
        return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader",
                "GIT_CONFIG_VALUE_0": f"Authorization: Basic {cred}"}
