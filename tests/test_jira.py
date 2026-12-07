"""Jira Cloud client and ticket key detection."""
import base64
import json

import httpx
import pytest

from review_desk.providers.jira import Jira, JiraError, adf_to_text, jira_base
from review_desk.tickets import find_keys

BASE = "https://x.atlassian.net"


def test_jira_base_drops_path():
    assert jira_base("https://x.atlassian.net/jira/") == BASE
    assert jira_base(" https://x.atlassian.net ") == BASE


def test_find_keys_order_dedupe_limit():
    texts = ["feature/ABC-1-x", "ABC-1 and DEF-22", "fix UTF-8, GHI-3, JKL-4"]
    assert find_keys(texts, []) == ["ABC-1", "DEF-22", "UTF-8"]
    assert find_keys(texts, ["abc", "GHI"]) == ["ABC-1", "GHI-3"]
    assert find_keys(["feature/abc-7-lowercase"], ["ABC"]) == ["ABC-7"]


def _t(text, **mark):
    return {"type": "text", "text": text, **mark}


def test_adf_to_text():
    doc = {"type": "doc", "content": [
        {"type": "heading", "attrs": {"level": 2}, "content": [_t("Goal")]},
        {"type": "paragraph", "content": [_t("Export for "), {"type": "mention", "attrs": {"text": "@Ann"}}]},
        {"type": "bulletList", "content": [
            {"type": "listItem", "content": [{"type": "paragraph", "content": [_t("CSV")]}]},
            {"type": "listItem", "content": [{"type": "paragraph", "content": [_t("per cohort")]}]}]},
        {"type": "codeBlock", "content": [_t("GET /export")]},
    ]}
    assert adf_to_text(doc).splitlines() == ["Goal", "Export for @Ann", "- CSV", "- per cohort", "GET /export"]
    assert adf_to_text(None) == "" and adf_to_text("plain") == "plain"


def _issue(**fields):
    return {"key": "ABC-1", "fields": {
        "summary": "Add export", "issuetype": {"name": "Story"}, "status": {"name": "In Progress"},
        "description": {"type": "doc", "content": [{"type": "paragraph", "content": [_t("Do it")]}]},
        "parent": {"key": "ABC-0", "fields": {"summary": "Parent summary"}},
        "comment": {"comments": [{"author": {"displayName": f"U{i}"},
                                  "body": {"type": "doc", "content": [{"type": "paragraph", "content": [_t(f"c{i}")]}]}}
                                 for i in range(12)]},
        **fields}}


async def test_issue_fetch_and_caps():
    seen = {}

    def handler(req: httpx.Request):
        seen["path"], seen["auth"] = req.url.path, req.headers["authorization"]
        seen["fields"] = req.url.params.get("fields")
        return httpx.Response(200, json=_issue(description="x" * 25000))

    jira = Jira(BASE + "/jira", "me@x.io", "tok", transport=httpx.MockTransport(handler))
    t = await jira.issue("ABC-1")
    await jira.close()
    assert seen["path"] == "/rest/api/3/issue/ABC-1"
    assert seen["auth"] == "Basic " + base64.b64encode(b"me@x.io:tok").decode()
    assert set(seen["fields"].split(",")) == {"summary", "issuetype", "status", "description", "parent", "comment"}
    assert t["url"] == f"{BASE}/browse/ABC-1"
    assert (t["key"], t["summary"], t["type"], t["status"]) == ("ABC-1", "Add export", "Story", "In Progress")
    assert t["parent"] == "ABC-0 Parent summary"
    assert len(t["description"]) == 20001 and t["description"].endswith("…")
    assert t["comments"] == [f"U{i}: c{i}" for i in range(2, 12)]  # last 10, oldest first
    json.dumps(t)  # goes into tickets.json as is


async def test_issue_comment_is_capped():
    long = {"type": "doc", "content": [{"type": "paragraph", "content": [_t("y" * 5000)]}]}
    jira = Jira(BASE, "me@x.io", "tok", transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json=_issue(comment={"comments": [{"author": {"displayName": "A"}, "body": long}]}))))
    t = await jira.issue("ABC-1")
    assert len(t["comments"][0]) == len("A: ") + 2001


@pytest.mark.parametrize("make, status", [
    (lambda req: httpx.Response(404, json={"errorMessages": ["Issue does not exist"]}), 404),
    (lambda req: httpx.Response(401, text="Unauthorized"), 401),
])
async def test_issue_http_errors(make, status):
    jira = Jira(BASE, "me@x.io", "tok", transport=httpx.MockTransport(make))
    with pytest.raises(JiraError) as e:
        await jira.issue("ABC-1")
    assert e.value.status == status and str(status) in str(e.value)


async def test_issue_network_error():
    def boom(req):
        raise httpx.ConnectTimeout("timed out", request=req)

    jira = Jira(BASE, "me@x.io", "tok", transport=httpx.MockTransport(boom))
    with pytest.raises(JiraError) as e:
        await jira.issue("ABC-1")
    assert e.value.status is None and "timed out" in str(e.value)


# ---------- final review fixes ----------

@pytest.mark.parametrize("response", [
    httpx.Response(301, headers={"location": "https://x.atlassian.net/rest/api/3/issue/ABC-1"}),
    httpx.Response(200, text="<html>Log in</html>"),
    httpx.Response(200, json=[1, 2]),
])
async def test_odd_responses_are_jira_errors(response):
    """C1: redirects, login pages and odd JSON are reported per key, they must not escape as other exceptions."""
    jira = Jira(BASE, "me@x.io", "tok", transport=httpx.MockTransport(lambda req: response))
    with pytest.raises(JiraError):
        await jira.issue("ABC-1")


async def test_parent_without_key_and_odd_adf_do_not_crash():
    odd = _issue(parent={"fields": {"summary": "no key"}},
                 description={"type": "doc", "content": ["junk", {"type": "paragraph", "content": [_t("ok"), 5]}]})
    jira = Jira(BASE, "me@x.io", "tok", transport=httpx.MockTransport(lambda req: httpx.Response(200, json=odd)))
    t = await jira.issue("ABC-1")
    assert t["description"] == "ok" and t["parent"] == "no key"


def test_find_keys_next_to_underscores():
    """I3: underscore branch names are common."""
    assert find_keys(["feature/ABC-123_export", "bugfix_ABC-9_login"], ["ABC"]) == ["ABC-123", "ABC-9"]
    assert find_keys(["ABC-12345x"], ["ABC"]) == ["ABC-12345"]


def test_adf_task_lists_tables_and_cards():
    """I4: acceptance criteria are often checkbox lists; tables and cards must keep their text."""
    cell = lambda text: {"type": "tableCell", "content": [{"type": "paragraph", "content": [_t(text)]}]}
    doc = {"type": "doc", "content": [
        {"type": "taskList", "content": [
            {"type": "taskItem", "attrs": {"state": "TODO"}, "content": [_t("export CSV")]},
            {"type": "taskItem", "attrs": {"state": "DONE"}, "content": [_t("auth check")]}]},
        {"type": "decisionList", "content": [{"type": "decisionItem", "content": [_t("use UTC")]}]},
        {"type": "table", "content": [
            {"type": "tableRow", "content": [cell("Field"), cell("Type")]},
            {"type": "tableRow", "content": [cell("id"), cell("uuid")]}]},
        {"type": "blockCard", "attrs": {"url": "https://docs.example/spec"}},
    ]}
    assert adf_to_text(doc).splitlines() == ["- [ ] export CSV", "- [x] auth check", "- use UTC",
                                             "Field | Type", "id | uuid", "https://docs.example/spec"]


def test_jira_base_normalizes_and_rejects():
    """I1: the stored URL is the Keychain account name, so it must be one canonical https site."""
    from review_desk.providers.jira import normalize_jira_url
    assert normalize_jira_url("x.atlassian.net") == BASE
    assert normalize_jira_url(" https://X.Atlassian.net/jira/ ") == BASE
    assert normalize_jira_url("") == ""
    for bad in ("http://x.atlassian.net", "ftp://x", "https://"):
        with pytest.raises(ValueError):
            normalize_jira_url(bad)
