"""Use cases behind the UI: refresh MR lists, run reviews (queued, N at a time), publish chosen comments, approve."""
import asyncio
import json
import re
import shutil
import textwrap
import time
import traceback
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, keychain
from .agents.prompt import build_prompt, write_context
from .agents.runner import AgentError, available_backends, pick_backend, run_agent
from .agents.schema import normalize_tickets
from .providers.jira import jira_base
from .tickets import lookup_tickets
from .agents.schema import SEVERITIES
from .gitcache import GitCache, line_position
from .providers.gitlab import GitLab
from .state import is_reviewer, mr_state
from .store import Store

SEV_LABEL = {"critical": "🔴 **Critical**", "important": "🟠 **Important**", "minor": "🟡 **Minor**"}


class ServiceError(Exception):
    pass


MERGED_OPTIONS = (0, 3, 5, 7, 14, 30)  # 0 = don't show merged MRs
MERGED_WINDOW = 14  # read this many days of merged MRs from GitLab; the UI filters down to the chosen N
MAX_CONCURRENCY = 10
MAX_RULES = 20_000  # characters of the common review rules
MAX_SIGNATURE = 1000
AUTO_REFRESH_OPTIONS = (0, 5, 15, 30)  # minutes; 0 = only by hand
REFRESH_AFTER_PUBLISH_SEC = 20  # re-reading the MR's status after posting gives up after this


def merge_info(mr: dict) -> dict:
    return {"has_conflicts": bool(mr.get("has_conflicts")), "merge_status": mr.get("detailed_merge_status"),
            "merge_check": mr.get("merge_status")}


UNCHECKED = ("unchecked", "checking", "cannot_be_merged_recheck", "cannot_be_merged_rechecking")


def settle_conflicts(state: dict, old: dict | None) -> dict:
    """GitLab reports has_conflicts=false until it has re-checked an MR (e.g. after the target branch moved), and MR
    lists don't trigger that check. While unchecked, keep the last known answer; 'cannot_be_merged_recheck' alone
    already says it could not be merged."""
    if state.get("merge_check") in UNCHECKED or state.get("merge_status") in UNCHECKED:
        state["has_conflicts"] = bool((old or {}).get("has_conflicts")) or \
            str(state.get("merge_check")).startswith("cannot_be_merged")
    return state


def keep_pipeline(state: dict, old: dict | None) -> dict:
    """Reading one MR doesn't read its pipelines: keep the known one while it is about the same head."""
    if "pipeline" not in state:
        same = old and old.get("head_sha") == state.get("head_sha")
        state["pipeline"] = old.get("pipeline") if same else None
    return state


def _cut(text: str, n: int = 160) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n] + "…"


def open_threads(mr: dict, review: dict | None) -> list[dict]:
    """My open threads, short, for the row's hover: what still waits for the author (a Waiting verdict with no new
    comments). The review's assessment is added when it rated the thread; one it rated fixed or answered waits for me
    to resolve it, not for the author, and is left out."""
    return _my_open(mr, review, done=False)


def fixed_threads(mr: dict, review: dict | None) -> list[dict]:
    """My open threads the review found fixed or answered: they wait for me to resolve them, shown apart in the row."""
    return _my_open(mr, review, done=True)


def _my_open(mr: dict, review: dict | None, done: bool) -> list[dict]:
    prev = {t.get("thread_id"): t for t in ((review or {}).get("result") or {}).get("previous_threads") or []}
    by_id = {t["id"]: t for t in mr.get("threads") or []}
    out = []
    for tid in mr.get("my_open_threads") or []:
        t, rated = by_id.get(tid), prev.get(tid) or {}
        if not t or not t.get("notes") or (rated.get("status") in DONE_THREAD) != done:
            continue
        first, last = t["notes"][0], t["notes"][-1]
        out.append({"where": f"{t['file']}:{t['line']}" if t.get("file") else "",
                    "first": _cut(first["body"]),
                    "last": f"{last['author']}: {_cut(last['body'])}" if len(t["notes"]) > 1 else "",
                    "status": rated.get("status"), "comment": _cut(rated.get("comment") or "")})
    return out


def computed_verdict(findings: list[dict]) -> str:
    live = {f["severity"] for f in findings if not f.get("dropped")}
    return "request_changes" if live & {"critical", "important"} else "approve"


def thread_by_default(findings: list[dict]) -> bool:
    """A general comment with something the author must act on is worth a resolvable thread."""
    return any(f["severity"] in ("critical", "important") for f in findings)


def location(f: dict) -> str:
    if not f.get("file"):
        return ""
    return f"`{f['file']}:{f['line']}`" if f.get("line") else f"`{f['file']}`"


def inline_body(f: dict) -> str:
    return f"{SEV_LABEL[f['severity']]} — {f['body_en']}"


VERDICT_LINE = {"approve": "✅ **Verdict: Approve**", "request_changes": "❌ **Verdict: Request changes**"}

# earlier threads of mine a follow-up review offers to resolve on publish: status -> ticked by default. Every one of
# mine still open is offered; fixed and answered (they wait for me, not the author) start ticked. Each has its own tick
# in the review panel: a One-message review is one thread holding many points, so the agent may call it not_addressed
# while most of it is fixed, and the user decides.
RESOLVE_DEFAULT = {"fixed": True, "answered": True, "not_addressed": False, "disputed": False}
DONE_THREAD = ("fixed", "answered")  # waits for me to resolve it, not for the author

POST_MODES = ("inline", "single")  # line comments (+ one note for findings without a line) | everything in one note


def general_note(findings: list[dict]) -> str:
    """One MR comment with the given findings grouped by severity, each prefixed with its file:line if it has one.
    Numbers run on across the groups, so "point 3" names one finding. A finding's own lists and code are indented
    under its number; the blank line after the label is needed: a list starting above 1 can't interrupt a paragraph."""
    parts, n = [], 0
    for sev in SEVERITIES:
        group = [f for f in findings if f["severity"] == sev]
        if group:
            lines = []
            for f in group:
                n += 1
                text = f"{location(f)} — {f['body_en']}" if location(f) else f["body_en"]
                marker = f"{n}. "
                lines.append(marker + textwrap.indent(text.strip(), " " * len(marker))[len(marker):])
            parts.append(SEV_LABEL[sev] + "\n\n" + "\n".join(lines))
    return "\n\n".join(parts)


def signature_block(text: str) -> str:
    """The signature as it stands under a comment. Two spaces keep its lines apart: Markdown joins them otherwise."""
    text = re.sub(r"(?<=\S)[ \t]*\n(?=[ \t]*\S)", "  \n", text.strip())
    return f"---\n\n{text}" if text else ""


class Service:
    def __init__(self, store: Store, transport=None):
        self.store = store
        self.settings = config.load_settings()
        self.slots = asyncio.Condition()  # agent runs at once <= settings["concurrency"], changeable at runtime
        self.active = 0
        self.tasks: dict[int, asyncio.Task] = {}
        self.refreshing: set[int] = set()
        self.progress: dict[int, list[int]] = {}  # repo id -> [open MRs read, open MRs listed], while refreshing
        self.transport = transport  # tests inject a fake GitLab
        self.refreshed_at: dict[int, float] = {}  # repo id -> last successful refresh (this process)
        self.refresh_errors: dict[int, str] = {}  # repo id -> why the last automatic refresh failed
        self.auto_tried_at: dict[int, float] = {}  # repo id -> last automatic attempt, failed ones included
        self.background: set[asyncio.Task] = set()  # automatic refreshes in flight

    # plumbing
    @asynccontextmanager
    async def provider(self, repo: dict):
        token = keychain.get_token(repo["id"])
        if not token:
            raise ServiceError(f"no token for repo {repo['name']}: set it in repo settings")
        gl = GitLab(repo["base_url"], repo["path"], token, transport=self.transport)
        try:
            yield gl
        finally:
            await gl.close()

    def git(self, repo: dict, gl: GitLab) -> GitCache:
        url = repo["git_url"] or gl.default_clone_url()
        return GitCache(repo["id"], url, gl.git_auth_env(url))

    @asynccontextmanager
    async def slot(self):
        async with self.slots:
            await self.slots.wait_for(lambda: self.active < self.settings["concurrency"])
            self.active += 1
        try:
            yield
        finally:
            async with self.slots:
                self.active -= 1
                self.slots.notify_all()

    async def update_settings(self, patch: dict):
        """UI-editable settings only; the rest stays in config.json."""
        clean = {}
        if "concurrency" in patch:
            n = patch["concurrency"]
            if not isinstance(n, int) or not 1 <= n <= MAX_CONCURRENCY:
                raise ServiceError(f"concurrency must be 1..{MAX_CONCURRENCY}")
            clean["concurrency"] = n
        if "merged_days" in patch:
            if patch["merged_days"] not in MERGED_OPTIONS:
                raise ServiceError(f"merged_days must be one of {MERGED_OPTIONS}")
            clean["merged_days"] = patch["merged_days"]
        if "auto_refresh_min" in patch:
            if patch["auto_refresh_min"] not in AUTO_REFRESH_OPTIONS:
                raise ServiceError(f"auto_refresh_min must be one of {AUTO_REFRESH_OPTIONS}")
            clean["auto_refresh_min"] = patch["auto_refresh_min"]
        if "review_rules" in patch:
            rules = patch["review_rules"]
            if not isinstance(rules, str) or len(rules) > MAX_RULES:
                raise ServiceError(f"review rules must be a text of up to {MAX_RULES} characters")
            clean["review_rules"] = rules.strip()
        if "signature" in patch:
            text = patch["signature"]
            if not isinstance(text, str) or len(text) > MAX_SIGNATURE:
                raise ServiceError(f"the signature must be a text of up to {MAX_SIGNATURE} characters")
            clean["signature"] = text.strip()
        if "verdict_with_lines" in patch:
            if not isinstance(patch["verdict_with_lines"], bool):
                raise ServiceError("verdict_with_lines must be true or false")
            clean["verdict_with_lines"] = patch["verdict_with_lines"]
        self.settings.update(clean)
        config.save_settings(clean)
        async with self.slots:  # a higher limit lets queued runs start right away
            self.slots.notify_all()

    def repo(self, repo_id: int) -> dict:
        r = self.store.repo(repo_id)
        if not r:
            raise ServiceError(f"repo {repo_id} not found")
        return r

    # MR lists
    async def refresh_repo(self, repo_id: int, quick: bool = False) -> list[dict]:
        """Re-read the repo's MRs from GitLab. quick (automatic refresh): an open MR whose updated_at and head are what
        we stored keeps its state and only re-reads approvals; merged rows we already have are kept as they are."""
        repo = self.repo(repo_id)
        self.refreshing.add(repo_id)
        try:
            async with self.provider(repo) as gl:
                me = await gl.me()
                git = self.git(repo, gl)
                listed = await gl.open_mrs(None if repo.get("all_mrs") else me)
                known = {m["iid"]: m for m in self.store.mrs(repo_id)}
                lim = asyncio.Semaphore(4)
                progress = self.progress[repo_id] = [0, len(listed)]

                def unchanged(m) -> dict | None:
                    k = known.get(m["iid"])
                    if quick and k and k.get("mode") not in ("error", "merged", "draft") and m.get("updated_at") \
                            and k.get("gl_updated_at") == m["updated_at"] and k.get("head_sha") == m.get("sha"):
                        return k
                    return None

                async def one(m):
                    state = await _one(m)
                    async with lim:
                        state["pipeline"] = await self._pipeline(gl, m["iid"], m.get("sha"))
                    state["reviewer"] = not repo.get("all_mrs") or is_reviewer(m, me)
                    progress[0] += 1
                    return state

                async def _one(m):
                    if m.get("draft"):  # not analysed, but approvals are shown: a draft can be approved too
                        async with lim:
                            approved_by = await self._approved_by(gl, m["iid"])
                        return {"iid": m["iid"], "title": m["title"], "url": m["web_url"], "draft": True,
                                "author": m["author"]["username"], "created_at": m.get("created_at"), **merge_info(m), "mode": "draft",
                                "approved_by": approved_by, "approved_by_me": me in approved_by}
                    if k := unchanged(m):  # approvals don't move updated_at: read them anyway
                        async with lim:
                            approved_by = await self._approved_by(gl, m["iid"])
                        if (me in approved_by) != bool(k.get("approved_by_me")):
                            k = None  # I (un)approved in GitLab: my approval counts as my last look, read it in full
                    if k:
                        return {**k, "title": m["title"], "url": m["web_url"], **merge_info(m),
                                "approved_by": approved_by, "approved_by_me": me in approved_by}
                    async with lim:
                        try:
                            return await mr_state(gl, git, m["iid"], me)
                        except Exception as e:  # one broken MR must not hide the rest
                            return {"iid": m["iid"], "title": m["title"], "url": m["web_url"], "draft": False,
                                    "author": m["author"]["username"], "created_at": m.get("created_at"), **merge_info(m), "mode": "error", "error": str(e),
                                    "approved_by_me": False}
                states = list(await asyncio.gather(*(one(m) for m in listed)))
                states = [settle_conflicts(s, known.get(s["iid"])) for s in states]
                states += await self._merged(gl, me, known if quick else None)
            self.store.replace_mrs(repo_id, states)
            self.refreshed_at[repo_id] = time.time()
            self.refresh_errors.pop(repo_id, None)
            return states
        finally:
            self.refreshing.discard(repo_id)
            self.progress.pop(repo_id, None)

    async def auto_refresh(self) -> list[int]:
        """Called by an open, visible dashboard tab (about once a minute). Starts a quick refresh, in the background, of
        every repo with a token whose last refresh is older than the chosen interval. Returns the repo ids started."""
        minutes = self.settings.get("auto_refresh_min") or 0
        if minutes <= 0:
            return []
        now, started = time.time(), []
        for repo in self.store.repos():
            rid = repo["id"]
            last = max(self.refreshed_at.get(rid) or self.store.mrs_refreshed_at(rid) or 0, self.auto_tried_at.get(rid, 0))
            if rid in self.refreshing or now - last < minutes * 60 - 30 or not keychain.has_token(rid):
                continue

            async def run(rid=rid):
                try:
                    await self.refresh_repo(rid, quick=True)
                except Exception as e:  # shown next to the repo; the next round tries again
                    self.refresh_errors[rid] = f"{type(e).__name__}: {e}"

            self.auto_tried_at[rid] = now  # a failed attempt also waits a full interval before the next one

            task = asyncio.create_task(run())
            self.background.add(task)
            task.add_done_callback(self.background.discard)
            started.append(rid)
        return started

    @staticmethod
    async def _approved_by(gl: GitLab, iid: int) -> list[str]:
        try:
            return [a["user"]["username"] for a in (await gl.approvals(iid)).get("approved_by", [])]
        except Exception:  # approval info is nice-to-have; don't drop the row
            return []

    @staticmethod
    async def _pipeline(gl: GitLab, iid: int, head_sha: str | None) -> dict | None:
        """CI of the MR's current head: {status, url}, or None (no pipeline for this commit yet, no CI, no access).
        Read on every refresh, quick ones too: a finished pipeline doesn't move the MR's updated_at.
        A merged results pipeline runs on a merge commit, not the head: when the newest pipeline is on GitLab's own merge
        ref of this MR (exactly refs/merge-requests/<iid>/merge, not a branch an author named '.../merge'), it stands
        for the head."""
        try:
            listed = await gl.pipelines(iid)
        except Exception:  # nice-to-have, like approvals
            return None
        for i, p in enumerate(listed or []):
            if p.get("sha") == head_sha or (i == 0 and p.get("ref") == f"refs/merge-requests/{iid}/merge"):
                return {"status": p.get("status"), "url": p.get("web_url")}
        return None

    async def _merged(self, gl: GitLab, me: str, known: dict | None = None) -> list[dict]:
        """MRs I review merged in the last MERGED_WINDOW days (the UI shows the chosen `merged_days` of them):
        lightweight read-only rows, one approvals call each; no git fetch, versions or discussions.
        GitLab filters by updated_after; merged_at is checked here."""
        days = self.settings.get("merged_days") or 0
        if days <= 0:
            return []
        days = max(days, MERGED_WINDOW)
        since = datetime.now(timezone.utc) - timedelta(days=days)
        listed = [m for m in await gl.merged_mrs(me, since.isoformat())
                  if m.get("merged_at") and datetime.fromisoformat(m["merged_at"].replace("Z", "+00:00")) >= since]
        lim = asyncio.Semaphore(4)

        async def one(m):
            k = (known or {}).get(m["iid"])
            if k and k.get("mode") == "merged":
                return k  # merged: nothing changes any more
            async with lim:
                approved_by = await self._approved_by(gl, m["iid"])
            return {"iid": m["iid"], "title": m["title"], "url": m["web_url"], "draft": False,
                    "author": m["author"]["username"], "created_at": m.get("created_at"), "mode": "merged", "merged_at": m["merged_at"],
                    "approved_by": approved_by, "approved_by_me": me in approved_by}

        return list(await asyncio.gather(*(one(m) for m in listed)))

    # reviews
    def start_review(self, repo_id: int, iid: int, backend: str | None = None, skill: str | None = None) -> int:
        """skill: None = the repo's default for that agent, "" = built-in method, else a skill name."""
        repo = self.repo(repo_id)
        state = self.store.mr(repo_id, iid) or {}
        if state.get("mode") == "merged":
            raise ServiceError(f"!{iid} is already merged: nothing to review")
        try:
            # explicit choice must exist; the repo default silently falls back to whatever is installed
            backend = pick_backend(backend, self.settings) if backend else pick_backend(
                repo["backend"] if repo["backend"] in available_backends(self.settings) else None, self.settings)
        except AgentError as e:
            raise ServiceError(str(e))
        if skill is None:  # each agent has its own skills, so its own default
            skill = repo.get("codex_skill" if backend == "codex" else "skill") or ""
        skill = skill.strip()
        review_id = self.store.add_review(repo_id, iid, state.get("head_sha", ""), state.get("mode", "full"), backend,
                                          skill)
        self.tasks[review_id] = asyncio.create_task(self._review(review_id, {**repo, "skill": skill}, iid, backend))
        return review_id

    def cancel_review(self, review_id: int):
        t = self.tasks.get(review_id)
        if t and not t.done():
            t.cancel()

    async def _review(self, review_id: int, repo: dict, iid: int, backend: str):
        run_dir = config.RUNS_DIR / str(review_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        workdir = run_dir / "code"
        git = None
        try:
            async with self.slot():
                self.store.set_review(review_id, status="running", run_dir=str(run_dir))
                async with self.provider(repo) as gl:
                    me = await gl.me()
                    git = self.git(repo, gl)
                    state = await mr_state(gl, git, iid, me, with_context=True)
                idiff = state.pop("_interdiff")
                old = self.store.mr(repo["id"], iid)
                self.store.put_mr(repo["id"], keep_pipeline(settle_conflicts(state, old), old))
                self.store.set_review(review_id, head_sha=state["head_sha"], mode=state["mode"])

                if state["mode"] == "no-changes":
                    verdict = "waiting_for_author" if state["my_open_threads"] else "no_changes"
                    self.store.set_review(review_id, status="done", result={
                        "verdict": verdict, "summary": "Nothing new since my last comments.",
                        "architecture": "", "previous_threads": [],
                        "open_threads": state["my_open_threads"]})
                    return

                diff = git.diff(state["base_sha"], state["head_sha"])
                await git.add_worktree(state["head_sha"], workdir)
                texts = [state["source_branch"], state["title"]]
                check = repo.get("jira_url") and state["mode"] != "replies"  # replies: no code review, no check
                if check:
                    texts += git.commit_subjects(state["base_sha"], state["head_sha"])
                tickets, lookup = await lookup_tickets(repo if check else {}, texts, transport=self.transport)
                extra = write_context(workdir, state, diff, idiff, tickets)
                prompt = build_prompt(repo, state, extra, backend, has_tickets=bool(tickets),
                                      common_rules=self.settings.get("review_rules") or "")
                out = await run_agent(backend, prompt, workdir, run_dir, self.settings, repo["skill"])

            # only blocks for tickets the agent was given (also when a fake or older runner skipped normalize)
            out["tickets"] = normalize_tickets(out.get("tickets"), [t["key"] for t in tickets])
            out["ticket_lookup"] = lookup
            findings = out.get("findings") or []
            if state["mode"] != "replies":
                out["verdict"] = computed_verdict(findings)
            self.store.add_findings(review_id, findings)
            self.store.set_review(review_id, status="done", result={k: v for k, v in out.items() if k != "findings"})
        except asyncio.CancelledError:
            self.store.set_review(review_id, status="failed", error="cancelled")
        except Exception as e:
            (run_dir / "error.txt").write_text(traceback.format_exc())
            self.store.set_review(review_id, status="failed", error=f"{type(e).__name__}: {e}")
        finally:
            if git and workdir.exists():
                await git.remove_worktree(workdir)
            elif workdir.exists():
                shutil.rmtree(workdir, ignore_errors=True)
            self.tasks.pop(review_id, None)

    # publishing
    def _split(self, review_id: int, mode: str) -> tuple[list[dict], list[dict]]:
        """Selected, not yet posted findings -> (line comments, findings for the one general note)."""
        if mode not in POST_MODES:
            raise ServiceError(f"mode must be one of {POST_MODES}")
        chosen = [f for f in self.store.findings(review_id) if f["selected"] and not f["posted_url"]]
        if mode == "single":
            return [], chosen
        inline = [f for f in chosen if f["file"] and f["line"]]
        return inline, [f for f in chosen if f not in inline]

    def _verdict_header(self, review_id: int) -> str:
        """The review's verdict and summary (as the panel shows them), once per review: '' after it was posted."""
        review = self.store.review(review_id) or {}
        res = review.get("result") or {}
        if review.get("verdict_url") or res.get("verdict") not in VERDICT_LINE:
            return ""
        summary = (res.get("summary") or res.get("summary_en") or "").strip()  # older reviews used summary_en
        return VERDICT_LINE[res["verdict"]] + (f"\n\n{summary}" if summary else "")

    def _general_body(self, review_id: int, general: list[dict], mode: str) -> str:
        """The general MR comment: the verdict header (until it is posted; with line comments only if the user
        switched it on), then the findings not posted on a line,
        then the user's signature. Nothing to say = no comment, so no signature either."""
        header = self._verdict_header(review_id) if mode == "single" or self.settings.get("verdict_with_lines") else ""
        parts = [p for p in (header, general_note(general) if general else "") if p]
        sign = signature_block(self.settings.get("signature") or "")
        return "\n\n".join([*parts, sign] if parts and sign else parts)

    def _resolvable(self, review: dict, skipped: list | None = None) -> list[dict]:
        """Earlier threads I started that are still open in GitLab: ticked when the review found them fixed, offered
        unticked otherwise. Resolving someone else's thread is not ours to do. Every earlier thread not offered goes
        into `skipped` with the reason, so the dialog can say why."""
        threads = {t["id"]: t for t in (self.store.mr(review["repo_id"], review["iid"]) or {}).get("threads", [])}
        out = []
        for p in (review.get("result") or {}).get("previous_threads") or []:
            t = threads.get(p.get("thread_id"))
            where = ((f"{t['file']}:{t['line']}" if t.get("line") else t["file"]) if t.get("file") else "") if t else ""
            if p.get("status") not in RESOLVE_DEFAULT:
                reason = f"unknown status {p.get('status')!r}"
            elif not t:
                reason = "not found in GitLab at the last Refresh"
            elif not t.get("started_by_me"):
                reason = "started by someone else"
            elif t.get("resolved") is None:
                reason = "a plain comment: GitLab can't resolve it"
            elif t.get("resolved"):
                reason = "already resolved"
            else:
                out.append({"id": t["id"], "status": p["status"], "where": where, "comment": p.get("comment") or "",
                            "checked": (review.get("resolve_choice") or {}).get(t["id"], RESOLVE_DEFAULT[p["status"]])})
                continue
            if skipped is not None:
                skipped.append({"id": p.get("thread_id"), "where": where, "comment": p.get("comment") or "",
                                "reason": reason})
        return out

    def set_resolve(self, review_id: int, thread_id: str, checked: bool):
        """The Resolve tick of one earlier thread in the review panel; publish resolves the ticked ones."""
        review = self.store.review(review_id)
        if not review:
            raise ServiceError("review not found")
        if thread_id not in {t["id"] for t in self._resolvable(review)}:
            raise ServiceError("this thread can't be resolved from here (not mine, already resolved or not open)")
        self.store.set_review(review_id, resolve_choice=json.dumps({**review["resolve_choice"], thread_id: bool(checked)}))

    def preview(self, review_id: int, mode: str) -> dict:
        inline, general = self._split(review_id, mode)
        return {"inline": [{"id": f["id"], "where": location(f), "body": inline_body(f)} for f in inline],
                "general": self._general_body(review_id, general, mode), "thread": thread_by_default(general),
                "resolve": self._resolvable(self.store.review(review_id), skipped := []), "resolve_skipped": skipped}

    @staticmethod
    async def _line_position(git, version: dict, diffs: dict, f: dict) -> dict:
        """GitLab's numbers for a line comment, read from the diff of the version commented on. Without the diff
        (clone gone, say) the line goes as before: fine for an added or removed line, GitLab refuses an unchanged one."""
        if f["file"] not in diffs:
            try:
                diffs[f["file"]] = await asyncio.to_thread(
                    git.file_diff, version["base_commit_sha"], version["head_commit_sha"], f["file"])
            except Exception:
                diffs[f["file"]] = None
        d = diffs[f["file"]]
        if d is None:
            return {"old_line" if f["side"] == "old" else "new_line": f["line"]}
        return line_position(d, f["line"], f["side"])

    async def publish(self, review_id: int, mode: str, general_override: str | None = None,
                      as_thread: bool | None = None, resolve: list[str] | None = None) -> dict:
        """Line comments are always threads in GitLab. The general comment is a thread when `as_thread`, or by
        default when it carries an important or critical finding; a plain comment for minors only."""
        review = self.store.review(review_id)
        if not review or review["status"] != "done":
            raise ServiceError("review is not finished")
        repo = self.repo(review["repo_id"])
        if (self.store.mr(repo["id"], review["iid"]) or {}).get("mode") == "merged":
            raise ServiceError(f"!{review['iid']} is merged: nothing to publish")
        inline, general = self._split(review_id, mode)
        offered = self._resolvable(review)
        # resolve=None: the ticks of the review panel; a list (API callers) is still limited to what is offered
        resolve = [t["id"] for t in offered if t["checked"]] if resolve is None else \
            [t for t in resolve if t in {o["id"] for o in offered}]
        report = {"inline": [], "general": None, "resolved": [], "resolve_errors": []}
        async with self.provider(repo) as gl:
            if inline:
                versions = await gl.versions(review["iid"])
                # comment against the version that was reviewed, so line numbers match even if the author pushed since
                version = next((v for v in versions if v["head_commit_sha"] == review["head_sha"]), versions[0])
                git, diffs = self.git(repo, gl), {}
            for f in inline:
                try:
                    url = await gl.post_inline(review["iid"], inline_body(f), version, f["file"],
                                               await self._line_position(git, version, diffs, f))
                    self.store.update_finding(f["id"], {"posted_url": url, "post_error": None})
                    report["inline"].append({"id": f["id"], "url": url})
                except Exception as e:
                    self.store.update_finding(f["id"], {"post_error": str(e)})
                    report["inline"].append({"id": f["id"], "error": str(e)})
            body = general_override if general_override is not None else self._general_body(review_id, general, mode)
            # a signature left alone (the text above it was deleted in the dialog) is not a comment
            if body.strip() not in ("", signature_block(self.settings.get("signature") or "")):
                thread = thread_by_default(general) if as_thread is None else as_thread
                url = await (gl.post_thread if thread else gl.post_note)(review["iid"], body)
                for f in general:
                    self.store.update_finding(f["id"], {"posted_url": url, "post_error": None})
                header = self._verdict_header(review_id)
                if header and header.split("\n\n", 1)[0] in body:  # not if the user cut it from the text
                    self.store.set_review(review_id, verdict_url=url)
                report["general"] = url
            for tid in resolve:
                try:
                    await gl.resolve_thread(review["iid"], tid)
                    report["resolved"].append(tid)
                except Exception as e:
                    report["resolve_errors"].append({"id": tid, "error": str(e)})
            await self._refresh_mr(repo, gl, review["iid"])
        return report

    async def _refresh_mr(self, repo: dict, gl: GitLab, iid: int, seen_at: str | None = None):
        """Read one MR's status again (after posting: New -> No changes). Best effort: the comments are out already."""
        old = self.store.mr(repo["id"], iid)
        if old is None or old.get("mode") == "merged":
            return  # dropped by a refresh (closed, not my review): stays dropped; mr_state would reopen a merged row
        try:  # the comments are out already: a slow GitLab or git fetch must not hold the publish response
            async def read():
                return await mr_state(gl, self.git(repo, gl), iid, await gl.me(), seen_at=seen_at)

            state = await asyncio.wait_for(read(), REFRESH_AFTER_PUBLISH_SEC)
        except Exception:
            return
        if state.get("draft"):
            state["mode"] = "draft"  # as refresh_repo lists drafts: reviewed by hand only
        self.store.put_mr(repo["id"], keep_pipeline(settle_conflicts(state, old), old))

    def patch_finding(self, finding_id: int, data: dict) -> dict | None:
        """Edit a finding, then keep the review's verdict in step with what will be posted: selected or already posted
        findings decide it (as computed_verdict does for a fresh review). Replies reviews keep the agent's verdict."""
        self.store.update_finding(finding_id, data)
        f = self.store.finding(finding_id)
        review = self.store.review(f["review_id"]) if f else None
        res = (review or {}).get("result") or {}
        # once posted, the verdict stays: the panel keeps matching the note in GitLab
        if review and review["mode"] != "replies" and res.get("verdict") in VERDICT_LINE and not review["verdict_url"]:
            live = {x["severity"] for x in self.store.findings(review["id"]) if x["selected"] or x["posted_url"]}
            verdict = "request_changes" if live & {"critical", "important"} else "approve"
            if verdict != res["verdict"]:
                self.store.set_review(review["id"], result={**res, "verdict": verdict})
        return f

    async def sync_posted(self, review_id: int) -> int:
        """Forget 'posted' for findings whose GitLab comment was deleted, so they can be published again in either mode.
        One discussions call; nothing is posted. Returns how many findings (and the verdict) were reset."""
        review = self.store.review(review_id)
        if not review:
            raise ServiceError("review not found")
        posted = [f for f in self.store.findings(review_id) if f["posted_url"]]
        if not posted and not review.get("verdict_url"):
            return 0
        async with self.provider(self.repo(review["repo_id"])) as gl:
            alive = {str(n.get("id")) for d in await gl.discussions(review["iid"]) for n in d["notes"]}
        verdict_gone = bool(review.get("verdict_url")) and review["verdict_url"].rpartition("#note_")[2] not in alive
        if verdict_gone:
            self.store.set_review(review_id, verdict_url="")
        gone = [f for f in posted if f["posted_url"].rpartition("#note_")[2] not in alive]
        for f in gone:
            self.store.update_finding(f["id"], {"posted_url": None,
                                                "post_error": "The comment was deleted in GitLab: it goes out again with "
                                                              "the next publish unless you untick it."})
        return len(gone) + verdict_gone

    async def approve(self, repo_id: int, iid: int, undo: bool = False):
        repo = self.repo(repo_id)
        state = self.store.mr(repo_id, iid) or {}
        if state.get("mode") == "merged":
            raise ServiceError(f"!{iid} is already merged")
        async with self.provider(repo) as gl:
            if undo:
                await gl.unapprove(iid)
            else:
                await gl.approve(iid, state.get("head_sha"))
            seen_at = None if undo else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")  # as GitLab writes times
            me = await gl.me() if state else None
            if state:
                by = [u for u in state.get("approved_by", []) if u != me]
                state["approved_by"] = by if undo else by + [me]
                state["approved_by_me"] = not undo
                self.store.put_mr(repo_id, state)
                if state.get("mode") not in ("draft", "error"):
                    await self._refresh_mr(repo, gl, iid, seen_at)  # an approval is my last look: New -> No changes

    # overview for the UI
    def overview(self) -> list[dict]:
        latest = self.store.latest_reviews()
        out = []
        for repo in self.store.repos():
            mrs = []
            for m in self.store.mrs(repo["id"]):
                r = latest.get((repo["id"], m["iid"]))
                if r and r["status"] == "failed" and m.get("mode") == "merged":
                    # nothing left to do about a failed run once the MR is merged: show the last finished one
                    r = self.store.latest_done_review(repo["id"], m["iid"])
                if r:
                    counts, posted = {s: 0 for s in SEVERITIES}, 0
                    for f in self.store.findings(r["id"]):
                        if f["selected"] or f["posted_url"]:  # as the verdict counts: what is (to be) posted
                            counts[f["severity"]] += 1
                        posted += bool(f.get("posted_url"))
                    r = {**r, "counts": counts, "posted": posted, "stale": bool(m.get("head_sha")) and r["head_sha"] != m.get("head_sha")}
                waiting = open_threads(m, r)
                if r and (r.get("result") or {}).get("verdict") == "waiting_for_author" and not waiting:
                    # Waiting = my open threads wait for the author; resolved since (or merged: nothing waits any
                    # more, and merged rows carry no threads), the review's own findings decide
                    r["verdict_why"] = "merged" if m.get("mode") == "merged" else "resolved"
                    r["verdict_now"] = "no_changes" if r.get("mode") == "no-changes" else \
                        "request_changes" if counts["critical"] or counts["important"] else "approve"
                desc = (m.get("description") or "").strip()
                mrs.append({**{k: v for k, v in m.items() if k not in ("threads", "description")},
                            "description_preview": desc[:600] + ("…" if len(desc) > 600 else ""), "review": r,
                            "open_threads": waiting, "fixed_threads": fixed_threads(m, r)})
            jira = bool(repo.get("jira_url") and repo.get("jira_email"))
            progress = self.progress.get(repo["id"])
            out.append({"repo": repo, "has_token": keychain.has_token(repo["id"]),
                        "has_jira_token": jira and keychain.has_jira_token(jira_base(repo["jira_url"]),
                                                                           repo["jira_email"]),
                        "refreshing": repo["id"] in self.refreshing, "mrs": mrs,
                        "progress": {"done": progress[0], "total": progress[1]} if progress else None,
                        "refreshed_at": self.refreshed_at.get(repo["id"]) or self.store.mrs_refreshed_at(repo["id"]),
                        "refresh_error": self.refresh_errors.get(repo["id"])})
        return out

    def _prompt_file(self, review_id: int) -> Path:
        return config.RUNS_DIR / str(review_id) / "prompt.md"

    def prompt(self, review_id: int) -> str:
        """The exact prompt the agent of this run got."""
        try:
            return self._prompt_file(review_id).read_text()
        except FileNotFoundError:
            raise ServiceError("no prompt saved for this review: the agent did not start, or its run folder was deleted")

    def review_detail(self, review_id: int) -> dict:
        r = self.store.review(review_id)
        if not r:
            raise ServiceError("review not found")
        mr = self.store.mr(r["repo_id"], r["iid"]) or {}
        threads = {t["id"]: t for t in mr.get("threads", [])}
        return {"review": r, "mr": {k: mr.get(k) for k in ("iid", "title", "url", "author", "mode", "approved_by_me",
                                                           "head_sha", "description", "diff_stats")},
                "threads": threads, "findings": self.store.findings(review_id), "resolve": self._resolvable(r),
                "has_prompt": self._prompt_file(review_id).is_file(),
                "elapsed": round((r["finished_at"] or time.time()) - r["created_at"])}


def dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)
