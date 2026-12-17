"""Review state of one MR for the current user. Port of the original mr_state.py.

mode:
  full       - I never commented or approved: review base..head
  follow-up  - the author changed the MR diff since my last comment (or approval): review the interdiff + my threads
  replies    - code unchanged, but others replied in my threads
  no-changes - nothing new since my comments
"""
import difflib

from .gitcache import GitCache
from .providers.gitlab import GitLab


APPROVED_NOTE = "approved this merge request"  # GitLab's system note on an approval


def build_threads(discussions: list[dict], me: str):
    """Threads of the MR and when I last looked at it: my last comment or approval (an approval without a comment
    still means I saw this version, so the MR is not New any more)."""
    threads, my_last = [], None
    for d in discussions:
        for n in d["notes"]:
            if n["system"] and n["author"]["username"] == me and n.get("body", "").startswith(APPROVED_NOTE) \
                    and (my_last is None or n["created_at"] > my_last):
                my_last = n["created_at"]
        notes = [n for n in d["notes"] if not n["system"]]
        if not notes:
            continue
        for n in notes:
            if n["author"]["username"] == me and (my_last is None or n["created_at"] > my_last):
                my_last = n["created_at"]
        pos = notes[0].get("position") or {}
        resolvable = [n for n in notes if n.get("resolvable")]
        threads.append({
            "id": d["id"],
            "file": pos.get("new_path") or pos.get("old_path"),
            "line": pos.get("new_line") or pos.get("old_line"),
            "resolved": all(n.get("resolved", False) for n in resolvable) if resolvable else None,
            "started_by_me": notes[0]["author"]["username"] == me,
            "i_participate": any(n["author"]["username"] == me for n in notes),
            "notes": [{"author": n["author"]["username"], "at": n["created_at"], "body": n["body"]} for n in notes],
        })
    return threads, my_last


def is_reviewer(mr: dict, me: str) -> bool:
    """Am I a reviewer of this MR (from a list or a single read)? Shown apart in the table when not."""
    return any(u["username"] == me for u in mr.get("reviewers") or [])


def version_at(versions: list[dict], when: str | None) -> dict | None:
    """The newest MR version that existed at `when` (versions are newest first)."""
    return next((v for v in versions if when and v["created_at"] <= when), None)


def interdiff(git: GitCache, old_v: dict, new_v: dict) -> dict[str, str]:
    """Per file: diff between the MR diff at old_v and at new_v. Rebases / target merges add no noise."""
    if old_v["head_commit_sha"] == new_v["head_commit_sha"]:
        return {}
    old = git.file_diffs(old_v["base_commit_sha"], old_v["head_commit_sha"])
    new = git.file_diffs(new_v["base_commit_sha"], new_v["head_commit_sha"])
    out = {}
    for path in sorted(set(old) | set(new)):
        a, b = old.get(path, ""), new.get(path, "")
        if a != b:
            out[path] = "".join(difflib.unified_diff(
                a.splitlines(True), b.splitlines(True), "MR-diff@my-comment", "MR-diff@now"))
    return out


def decide_mode(my_last, changed_files, replies) -> str:
    if not my_last:
        return "full"
    if changed_files:
        return "follow-up"
    if replies:
        return "replies"
    return "no-changes"


async def mr_state(gl: GitLab, git: GitCache, iid: int, me: str, with_context: bool = False,
                   seen_at: str | None = None) -> dict:
    """seen_at: when I approved just now. GitLab writes the approval note in a background job, so it may be missing."""
    mr = await gl.mr(iid)
    versions = await gl.versions(iid)
    discussions = await gl.discussions(iid)
    approvals = await gl.approvals(iid)

    threads, my_last = build_threads(discussions, me)
    my_last = max(filter(None, (my_last, seen_at)), default=None)
    v_at_me = version_at(versions, my_last)
    shas = [mr["sha"], (mr.get("diff_refs") or {}).get("base_sha")]
    if v_at_me:
        shas += [v_at_me["base_commit_sha"], v_at_me["head_commit_sha"],
                 versions[0]["base_commit_sha"], versions[0]["head_commit_sha"]]
    await git.sync(iid, mr["target_branch"], [s for s in shas if s])

    idiff = interdiff(git, v_at_me, versions[0]) if v_at_me else None
    changed_files = list(idiff) if idiff is not None else None
    replies = [{"thread": t["id"], **n} for t in threads if t["i_participate"] for n in t["notes"]
               if my_last and n["at"] > my_last and n["author"] != me]
    approved_by = [a["user"]["username"] for a in approvals.get("approved_by", [])]
    base_sha = (mr.get("diff_refs") or {}).get("base_sha")
    try:
        diff_stats = git.diff_stats(base_sha, mr["sha"]) if base_sha else None
    except Exception:  # only shown in the panel: a git hiccup must not fail the refresh
        diff_stats = None

    state = {
        "iid": iid,
        "mode": decide_mode(my_last, changed_files, replies),
        "url": mr["web_url"],
        "title": mr["title"],
        "draft": mr.get("draft", False),
        "author": mr["author"]["username"],
        "reviewer": is_reviewer(mr, me),
        "created_at": mr.get("created_at"),
        "has_conflicts": bool(mr.get("has_conflicts")),
        "merge_status": mr.get("detailed_merge_status"),  # mergeable, conflict, need_rebase, ci_must_pass, ...
        "merge_check": mr.get("merge_status"),  # GitLab's own check state: has_conflicts is stale while unchecked
        "source_branch": mr["source_branch"],
        "target_branch": mr["target_branch"],
        "head_sha": mr["sha"],
        "gl_updated_at": mr.get("updated_at"),  # quick refresh: same updated_at and head = nothing to re-read
        "base_sha": (mr.get("diff_refs") or {}).get("base_sha"),
        "changes_count": mr.get("changes_count"),
        "diff_stats": diff_stats,
        "description": mr.get("description") or "",
        "reviewers": [r["username"] for r in mr.get("reviewers", [])],
        "approved_by": approved_by,
        "approved_by_me": me in approved_by,
        "my_last_comment_at": my_last,
        "rebased_or_target_moved_since_me": bool(v_at_me) and v_at_me["base_commit_sha"] != versions[0]["base_commit_sha"],
        "author_changed_files_since_me": changed_files,
        "my_open_threads": [t["id"] for t in threads if t["i_participate"] and t["resolved"] is False],
        "replies_after_my_last_comment": replies,
        "threads": threads,
        "latest_version": versions[0] if versions else None,
    }
    if with_context:
        state["_interdiff"] = idiff or {}
    return state
