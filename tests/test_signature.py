"""The signature under the general comment: set once in Settings, added by Review Desk, never by the agent."""
import pytest
from test_review_rules import svc  # noqa: F401  (fixture)

from review_desk.service import ServiceError

TAIL = "\n\n---\n\nSenior Rubber Duck"


class FakeGitLab:
    def __init__(self):
        self.posted = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass

    async def post_note(self, iid, body):
        self.posted.append(body)
        return "https://gl/note"

    post_thread = post_note


@pytest.fixture
def gl(svc, monkeypatch):  # noqa: F811
    gl = FakeGitLab()
    monkeypatch.setattr(svc, "provider", lambda repo: gl)
    return gl


def review(svc, verdict=None):  # noqa: F811
    repo = svc.store.add_repo({"name": "x", "base_url": "https://gl", "path": "g/x"})
    rid = svc.store.add_review(repo, 7, "h", "full", "claude")
    import json
    result = {"verdict": verdict, "summary": "Fine."} if verdict else {}
    svc.store.set_review(rid, status="done", result=json.dumps(result))
    return rid


async def test_signature_closes_the_general_comment(svc, gl):  # noqa: F811
    rid = review(svc, "approve")
    plain = svc.preview(rid, "single")["general"]
    await svc.update_settings({"signature": "  Senior Rubber Duck \n"})
    assert svc.preview(rid, "single")["general"] == plain + TAIL
    await svc.publish(rid, "single")
    assert gl.posted == [plain + TAIL]


async def test_signature_alone_is_never_posted(svc, gl):  # noqa: F811
    await svc.update_settings({"signature": "Senior Rubber Duck"})
    rid = review(svc)
    assert svc.preview(rid, "single")["general"] == ""
    report = await svc.publish(rid, "single", general_override=TAIL)  # the text above it was deleted in the dialog
    assert report["general"] is None and gl.posted == []


async def test_signature_can_be_cut_from_one_comment(svc, gl):  # noqa: F811
    await svc.update_settings({"signature": "Senior Rubber Duck"})
    await svc.publish(review(svc, "approve"), "single", general_override="Just this.")
    assert gl.posted == ["Just this."]


async def test_signature_lines_stay_separate_lines_in_markdown(svc):  # noqa: F811
    await svc.update_settings({"signature": "Rubber\nDuck\n\nQuack"})
    assert svc.preview(review(svc, "approve"), "single")["general"].endswith("---\n\nRubber  \nDuck\n\nQuack")


async def test_bad_signature_is_refused(svc):  # noqa: F811
    for bad in (5, None, "x" * 1001):
        with pytest.raises(ServiceError):
            await svc.update_settings({"signature": bad})


async def test_verdict_with_line_comments_is_off_until_switched_on(svc):  # noqa: F811
    assert svc.settings["verdict_with_lines"] is False
    with pytest.raises(ServiceError):
        await svc.update_settings({"verdict_with_lines": "yes"})
    await svc.update_settings({"verdict_with_lines": True})
    assert svc.preview(review(svc, "approve"), "inline")["general"].startswith("✅ **Verdict: Approve**")
