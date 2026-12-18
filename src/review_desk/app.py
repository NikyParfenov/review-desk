"""FastAPI app: JSON API + static single-page UI. Binds to localhost only."""
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, keychain
from .agents.prompt import built_in_rules
from .agents.runner import BACKENDS, available_backends
from .agents.skills import list_codex_skills, list_skills
from .providers.jira import normalize_jira_url
from .service import Service, ServiceError
from .store import Store

STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "localhost"}


def _hostname(value: str) -> str:
    return (urlsplit(f"//{value}").hostname or "") if value else ""


class RepoIn(BaseModel):
    name: str
    project: str = ""
    provider: str = "gitlab"
    base_url: str
    path: str
    git_url: str = ""
    backend: str = ""
    instructions: str = ""
    skill: str = ""  # default for Claude runs
    codex_skill: str = ""  # default for Codex runs
    jira_url: str = ""
    jira_email: str = ""
    jira_keys: str = ""
    all_mrs: bool = False  # list every open MR, not only those where I am a reviewer
    token: str | None = None  # stored in keychain, never in the DB
    jira_token: str | None = None  # same: Keychain only


class RepoDefaultsIn(BaseModel):
    """What the repo header changes: default agent and review method, which MRs are listed. Unknown keys are refused."""
    model_config = {"extra": "forbid"}
    backend: str | None = None
    skill: str | None = Field(None, max_length=200)
    codex_skill: str | None = Field(None, max_length=200)
    all_mrs: bool | None = None


class ReviewIn(BaseModel):
    backend: str | None = None
    skill: str | None = None  # None = repo default, "" = built-in method


class FindingPatch(BaseModel):
    severity: str | None = None
    body_en: str | None = None
    selected: bool | None = None
    post_mode: str | None = None


class ResolveTick(BaseModel):
    checked: bool


class PublishIn(BaseModel):
    mode: str = "inline"  # "inline": line comments; "single": all findings in one comment
    general_body: str | None = None
    as_thread: bool | None = None  # general comment as a resolvable thread; None = thread if important/critical
    resolve: list[str] | None = None  # None = the panel's Resolve ticks; a list is limited to the offered threads


def create_app(service: Service | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        config.ensure_dirs()
        app.state.svc = service or Service(Store(config.DB_PATH))
        yield

    app = FastAPI(title="Review Desk", lifespan=lifespan)

    @app.exception_handler(ServiceError)
    async def svc_err(_: Request, e: ServiceError):
        return JSONResponse({"detail": str(e)}, status_code=400)

    def svc(req: Request) -> Service:
        return req.app.state.svc

    @app.middleware("http")
    async def local_only(req: Request, call_next):
        """Binding to 127.0.0.1 is not enough: any web page can send requests to localhost.
        - Host must be local: blocks DNS rebinding (evil.com resolving to 127.0.0.1 reads and calls the API as same-origin;
          it could point a repo at its own GitLab URL and get the token sent there on refresh).
        - Writes must come from this UI: a browser always sends Origin on cross-site POST/PUT/PATCH/DELETE (CSRF).
          No Origin = not a browser page (curl, tests), allowed."""
        host = req.headers.get("host", "")
        if _hostname(host) not in LOCAL_HOSTS:
            return JSONResponse({"detail": "forbidden host"}, status_code=403)
        origin = req.headers.get("origin")
        if req.method not in ("GET", "HEAD", "OPTIONS") and origin is not None and urlsplit(origin).netloc != host:
            return JSONResponse({"detail": "forbidden origin"}, status_code=403)
        return await call_next(req)

    @app.middleware("http")
    async def no_stale_ui(req: Request, call_next):
        """The UI is local and tiny: always revalidate, so a new version never runs with an old index.html."""
        resp = await call_next(req)
        if req.url.path == "/" or req.url.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/overview")
    def overview(req: Request):
        s = svc(req)
        return {"repos": s.overview(), "concurrency": s.settings["concurrency"],
                "merged_days": s.settings.get("merged_days") or 0,
                "auto_refresh_min": s.settings.get("auto_refresh_min") or 0,
                "backends": available_backends(s.settings),
                "review_rules": s.settings.get("review_rules") or "",
                "signature": s.settings.get("signature") or "",
                "verdict_with_lines": bool(s.settings.get("verdict_with_lines")),
                "running": s.active, "queued": len(s.tasks) - s.active, "config_path": str(config.CONFIG_PATH)}

    @app.post("/api/refresh-auto")
    async def refresh_auto(req: Request):
        """Pinged by a visible dashboard tab; the server decides which repos are due (see Service.auto_refresh)."""
        return {"started": await svc(req).auto_refresh()}

    @app.patch("/api/settings")
    async def patch_settings(body: dict, req: Request):
        await svc(req).update_settings(body)
        return {"ok": True}

    @app.get("/api/skills")
    def skills():
        """Per agent: Claude can't call a Codex skill and vice versa."""
        return {"claude": list_skills(), "codex": list_codex_skills()}

    @app.get("/api/built-in-rules")
    def get_built_in_rules():
        return {"text": built_in_rules()}

    def repo_data(body: RepoIn) -> dict:
        """Validated row data. Runs before anything is written, so a 400 leaves no half-saved repo or token."""
        data = body.model_dump(exclude={"token", "jira_token"})
        for k in ("jira_url", "jira_email", "jira_keys"):  # the Keychain account is built from these
            data[k] = data[k].strip()
        try:
            data["jira_url"] = normalize_jira_url(data["jira_url"])
        except ValueError as e:
            raise HTTPException(400, str(e))
        if body.jira_token and not (data["jira_url"] and data["jira_email"]):
            raise HTTPException(400, "Jira token needs the Jira URL and email")
        return data

    def save_tokens(repo_id: int, body: RepoIn, data: dict):
        if body.token:
            keychain.set_token(repo_id, body.token)
        if body.jira_token:
            keychain.set_jira_token(data["jira_url"], data["jira_email"], body.jira_token)

    @app.post("/api/repos")
    def add_repo(body: RepoIn, req: Request):
        data = repo_data(body)
        repo_id = svc(req).store.add_repo(data)
        save_tokens(repo_id, body, data)
        return {"id": repo_id}

    @app.patch("/api/repos/{repo_id}/defaults")
    def patch_repo_defaults(repo_id: int, body: RepoDefaultsIn, req: Request):
        store = svc(req).store
        if not store.repo(repo_id):
            raise HTTPException(404, "repo not found")
        data = {k: v.strip() if isinstance(v, str) else v for k, v in body.model_dump(exclude_none=True).items()}
        if "backend" in data and data["backend"] not in BACKENDS:
            raise HTTPException(400, f"backend must be one of {', '.join(BACKENDS)}")
        store.update_repo(repo_id, data)
        return {"ok": True}

    @app.put("/api/repos/{repo_id}")
    def update_repo(repo_id: int, body: RepoIn, req: Request):
        data = repo_data(body)
        svc(req).store.update_repo(repo_id, data)
        save_tokens(repo_id, body, data)
        return {"ok": True}

    @app.delete("/api/repos/{repo_id}")
    def delete_repo(repo_id: int, req: Request):
        svc(req).store.delete_repo(repo_id)
        keychain.delete_token(repo_id)
        return {"ok": True}

    @app.post("/api/repos/{repo_id}/refresh")
    async def refresh(repo_id: int, req: Request, quick: bool = False):
        try:
            states = await svc(req).refresh_repo(repo_id, quick)
        except ServiceError:
            raise
        except Exception as e:
            raise HTTPException(502, f"{type(e).__name__}: {e}")
        return {"count": len(states)}

    @app.post("/api/repos/{repo_id}/mrs/{iid}/review")
    async def review(repo_id: int, iid: int, body: ReviewIn, req: Request):
        # async: start_review schedules a task on the running loop (a sync endpoint runs in a thread without one)
        return {"review_id": svc(req).start_review(repo_id, iid, body.backend, body.skill)}

    @app.post("/api/repos/{repo_id}/mrs/{iid}/approve")
    async def approve(repo_id: int, iid: int, req: Request, undo: bool = False):
        try:
            await svc(req).approve(repo_id, iid, undo)
        except ServiceError:
            raise
        except Exception as e:
            raise HTTPException(502, str(e))
        return {"ok": True}

    @app.get("/api/reviews/{review_id}")
    def review_detail(review_id: int, req: Request):
        return svc(req).review_detail(review_id)

    @app.get("/api/reviews/{review_id}/prompt")
    def review_prompt(review_id: int, req: Request):
        return {"prompt": svc(req).prompt(review_id)}

    @app.post("/api/reviews/{review_id}/cancel")
    async def cancel(review_id: int, req: Request):
        svc(req).cancel_review(review_id)
        return {"ok": True}

    @app.patch("/api/findings/{finding_id}")
    def patch_finding(finding_id: int, body: FindingPatch, req: Request):
        data = body.model_dump(exclude_none=True)
        if "selected" in data:
            data["selected"] = int(data["selected"])
        return svc(req).patch_finding(finding_id, data)

    @app.post("/api/reviews/{review_id}/sync-posted")
    async def sync_posted(review_id: int, req: Request):
        try:
            return {"reset": await svc(req).sync_posted(review_id)}
        except ServiceError:
            raise
        except Exception as e:  # GitLab unreachable etc.: the panel still opens
            raise HTTPException(502, str(e))

    @app.put("/api/reviews/{review_id}/resolve/{thread_id}")
    def set_resolve(review_id: int, thread_id: str, body: ResolveTick, req: Request):
        svc(req).set_resolve(review_id, thread_id, body.checked)
        return {"ok": True}

    @app.get("/api/reviews/{review_id}/preview")
    def preview(review_id: int, req: Request, mode: str = "inline"):
        return svc(req).preview(review_id, mode)

    @app.post("/api/reviews/{review_id}/publish")
    async def publish(review_id: int, body: PublishIn, req: Request):
        try:
            return await svc(req).publish(review_id, body.mode, body.general_body, body.as_thread, body.resolve)
        except ServiceError:
            raise
        except Exception as e:
            raise HTTPException(502, str(e))

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def main():
    import argparse

    import uvicorn
    p = argparse.ArgumentParser(description="Review Desk: local MR review dashboard")
    p.add_argument("--port", type=int, default=8765)
    a = p.parse_args()
    uvicorn.run(create_app(), host="127.0.0.1", port=a.port)
