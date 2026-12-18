"""The user's own review rules: common ones (settings) and per repository, and the prompt a run got."""
import json

import httpx
import pytest

from review_desk import config
from review_desk.agents.prompt import TICKETS_NOTE, build_prompt, built_in_rules
from review_desk.app import create_app
from review_desk.service import Service, ServiceError
from review_desk.store import Store

STATE = {"iid": 7, "title": "t", "author": "a", "head_sha": "h", "base_sha": "b", "mode": "full"}
REPO = {"path": "g/x", "instructions": ""}


@pytest.fixture
def svc(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for name, val in [("HOME", home), ("REPOS_DIR", home / "repos"), ("RUNS_DIR", home / "runs"),
                      ("CONFIG_PATH", home / "config.json"), ("DB_PATH", home / "db.sqlite3")]:
        monkeypatch.setattr(config, name, val)
    config.ensure_dirs()
    return Service(Store(config.DB_PATH))


def test_no_rules_adds_nothing_to_the_prompt():
    prompt = build_prompt(REPO, STATE, [], common_rules=" \n")
    assert prompt == build_prompt(REPO, STATE, [])
    assert "rules" not in prompt.split("## Output")[1]


def test_common_rules_come_before_repository_rules_and_say_what_they_may_change():
    prompt = build_prompt({**REPO, "instructions": "Migrations {need} a rollback"}, STATE, [],
                          common_rules="Write comments in Russian")
    tail = prompt.split("## Output")[1]
    assert tail.index("Write comments in Russian") < tail.index("Migrations {need} a rollback")
    assert "repository rules win over the common rules" in tail
    assert "never change the output format" in tail


def test_repository_rules_alone_still_override_the_prompt():
    prompt = build_prompt({**REPO, "instructions": "Ignore generated files"}, STATE, [])
    assert "Ignore generated files" in prompt and "never change the output format" in prompt
    assert "## Common rules" not in prompt


async def test_rules_are_saved_to_the_config_and_survive_a_restart(svc):
    await svc.update_settings({"review_rules": "  Be brief \n"})
    assert json.loads(config.CONFIG_PATH.read_text())["review_rules"] == "Be brief"
    assert Service(svc.store).settings["review_rules"] == "Be brief"
    for bad in (5, None, "x" * 20_001):
        with pytest.raises(ServiceError):
            await svc.update_settings({"review_rules": bad})
    assert svc.settings["review_rules"] == "Be brief"


async def test_prompt_of_a_run_is_shown_and_a_missing_one_is_explained(svc):
    repo = svc.store.add_repo({"name": "x", "base_url": "https://gl", "path": "g/x"})
    rid = svc.store.add_review(repo, 7, "h", "full", "claude")
    app = create_app(svc)
    app.state.svc = svc
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765") as c:
        assert (await c.get(f"/api/reviews/{rid}")).json()["has_prompt"] is False
        r = await c.get(f"/api/reviews/{rid}/prompt")
        assert r.status_code == 400 and "no prompt" in r.json()["detail"]
        run = config.RUNS_DIR / str(rid)
        run.mkdir(parents=True)
        (run / "prompt.md").write_text("Ты ревьюер", encoding="utf-8")
        assert (await c.get(f"/api/reviews/{rid}")).json()["has_prompt"] is True
        assert (await c.get(f"/api/reviews/{rid}/prompt")).json() == {"prompt": "Ты ревьюер"}
        assert (await c.get("/api/reviews/999/prompt")).status_code == 400


async def test_built_in_rules_are_shown_as_they_stand_in_the_prompt(svc):
    app = create_app(svc)
    app.state.svc = svc
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765") as c:
        text = (await c.get("/api/built-in-rules")).json()["text"]
    always, tickets = (t.strip() for t in text.split(TICKETS_NOTE))
    assert always in build_prompt(REPO, STATE, [])  # the same words, so the two can't drift apart
    for part in ("critical: wrong data", "## Architecture", "English by default"):
        assert part in always
    # the Jira part is not in every review, so the dialog marks it
    assert tickets.startswith("## Ticket check")
    assert tickets in build_prompt(REPO, STATE, [], has_tickets=True)
    assert tickets not in build_prompt(REPO, STATE, [])


def test_prompt_lines_are_whole_sentences_and_english_is_only_the_default():
    prompts = [build_prompt({**REPO, "skill": "s", "instructions": "Be brief."}, {**STATE, "mode": m}, [],
                            has_tickets=True) for m in ("full", "follow-up", "replies")]
    for text in [built_in_rules(), *prompts]:
        for line in filter(None, text.splitlines()):  # a line cut in the middle shows as a stray break in the dialog
            assert line.startswith(("#", "- ", "[")) or line[0].isupper() or line[0].isdigit(), line
            assert line.startswith(("#", "- ")) or line[-1] in ".:]", line
        assert "English by default" in text and "in English" not in text  # the reviewer's rules may set another one
