"""Local bare cache clone per repo. Never touches the user's own working copies.

Agents get a throwaway detached worktree of this clone at the MR head; it is removed after the run.
"""
import asyncio
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import config

_locks: dict[int, asyncio.Lock] = {}


def _lock(repo_id: int) -> asyncio.Lock:
    return _locks.setdefault(repo_id, asyncio.Lock())


GIT_TIMEOUT_SEC = 300  # one git command (a fetch over the network included); a hung one is killed
CLONE_TIMEOUT_SEC = 1800  # the first clone of a big repo


class GitCache:
    def __init__(self, repo_id: int, clone_url: str, auth_env: dict):
        self.repo_id = repo_id
        self.clone_url = clone_url
        self.auth_env = auth_env
        self.git_dir = config.REPOS_DIR / f"{repo_id}.git"

    def _git(self, *args, auth=False) -> str:
        env = None
        if auth:
            env = {**os.environ, **self.auth_env, "GIT_TERMINAL_PROMPT": "0"}
        r = subprocess.run(["git", "--git-dir", str(self.git_dir), *args], capture_output=True, text=True, env=env,
                           timeout=GIT_TIMEOUT_SEC)
        if r.returncode:
            raise RuntimeError(f"git {' '.join(args[:3])}: {r.stderr.strip()[:500]}")
        return r.stdout

    def _ensure_clone(self):
        if (self.git_dir / "HEAD").exists():
            return
        env = {**os.environ, **self.auth_env, "GIT_TERMINAL_PROMPT": "0"}
        r = subprocess.run(["git", "clone", "--bare", "--quiet", self.clone_url, str(self.git_dir)],
                           capture_output=True, text=True, env=env, timeout=CLONE_TIMEOUT_SEC)
        if r.returncode:
            shutil.rmtree(self.git_dir, ignore_errors=True)
            raise RuntimeError(f"git clone failed: {r.stderr.strip()[:500]}")

    def _has(self, sha: str) -> bool:
        return subprocess.run(["git", "--git-dir", str(self.git_dir), "cat-file", "-e", f"{sha}^{{commit}}"],
                              capture_output=True, timeout=GIT_TIMEOUT_SEC).returncode == 0

    def _sync(self, iid: int, target_branch: str, shas: list[str]):
        self._ensure_clone()
        self._git("fetch", "--quiet", "origin", f"+refs/merge-requests/{iid}/head:refs/rd/mr/{iid}",
                  f"+refs/heads/{target_branch}:refs/rd/target/{target_branch}", auth=True)
        for sha in shas:
            if sha and not self._has(sha):
                self._git("fetch", "--quiet", "origin", sha, auth=True)

    async def sync(self, iid: int, target_branch: str, shas: list[str]):
        async with _lock(self.repo_id):
            await asyncio.to_thread(self._sync, iid, target_branch, shas)

    def diff(self, base: str, head: str) -> str:
        return self._git("diff", "--no-color", base, head)

    def file_diff(self, base: str, head: str, path: str) -> str:
        return self._git("diff", "--no-color", base, head, "--", path)

    def diff_stats(self, base: str, head: str) -> dict:
        """Size of the MR: files changed, lines added and deleted (binary files count as files only)."""
        files = added = deleted = 0
        for line in self._git("diff", "--numstat", base, head).splitlines():
            a, d, _ = line.split("\t", 2)
            files += 1
            added += int(a) if a.isdigit() else 0
            deleted += int(d) if d.isdigit() else 0
        return {"files": files, "additions": added, "deletions": deleted}

    def commit_subjects(self, base: str, head: str) -> list[str]:
        """First lines of the MR's commits, oldest first (ticket keys often live there)."""
        return self._git("log", "--reverse", "--format=%s", f"{base}..{head}").splitlines()

    def file_diffs(self, base: str, head: str) -> dict[str, str]:
        """{path: diff body} for base..head, hunk line numbers stripped so pure line shifts compare equal."""
        out, path = {}, None
        for line in self.diff(base, head).splitlines(True):
            if line.startswith("diff --git "):
                path = line.rsplit(" b/", 1)[1].strip()
                out[path] = ""
            elif path and not line.startswith("index "):
                out[path] += re.sub(r"^@@ [^@]* @@", "@@", line)
        return out

    async def add_worktree(self, sha: str, dest: Path):
        async with _lock(self.repo_id):
            await asyncio.to_thread(self._git, "worktree", "add", "--detach", "--force", str(dest), sha)

    async def remove_worktree(self, dest: Path):
        async with _lock(self.repo_id):
            def rm():
                subprocess.run(["git", "--git-dir", str(self.git_dir), "worktree", "remove", "--force", str(dest)],
                               capture_output=True, timeout=GIT_TIMEOUT_SEC)
                shutil.rmtree(dest, ignore_errors=True)
                subprocess.run(["git", "--git-dir", str(self.git_dir), "worktree", "prune"], capture_output=True,
                               timeout=GIT_TIMEOUT_SEC)
            await asyncio.to_thread(rm)


_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def line_position(file_diff: str, line: int, side: str) -> dict:
    """GitLab's line numbers for a comment on `line` (head line for side=new, base line for side=old) in one file's
    diff: an added line has only new_line, a removed one only old_line, any other line both. GitLab refuses an unchanged
    line given one number ("line_code can't be blank"), and the other number shifts by what the hunks above added."""
    old = new = 0  # last line numbers seen on each side
    in_hunk = False
    for text in file_diff.splitlines():
        m = _HUNK.match(text)
        if m:
            o, n = int(m.group(1)), int(m.group(2))
            if line < (n if side == "new" else o):  # between hunks: the shift so far holds
                break
            old, new, in_hunk = o - 1, n - 1, True
        elif not in_hunk or text.startswith("\\"):  # file headers, "\ No newline at end of file"
            continue
        elif text.startswith("+"):
            new += 1
            if side == "new" and new == line:
                return {"new_line": line}
        elif text.startswith("-"):
            old += 1
            if side == "old" and old == line:
                return {"old_line": line}
        elif text.startswith(" ") or text == "":
            old += 1
            new += 1
            if (new if side == "new" else old) == line:
                return {"old_line": old, "new_line": new}
        else:  # the next file's "diff --git"
            in_hunk = False
    shift = new - old  # past the last line counted: unchanged, shifted by what the hunks above added
    return {"old_line": line - shift, "new_line": line} if side == "new" else {"old_line": line, "new_line": line + shift}
