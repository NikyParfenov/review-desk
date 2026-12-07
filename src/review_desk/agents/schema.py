"""Output contract for review agents. Strict (all keys required, no extras) so Codex --output-schema accepts it too."""

VERDICTS = ["approve", "approve_with_comments", "request_changes", "waiting_for_author", "no_changes"]
SEVERITIES = ["critical", "important", "minor"]


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


FINDING = _obj({
    "severity": {"type": "string", "enum": SEVERITIES},
    "file": {"type": ["string", "null"], "description": "repo-relative path, null for MR-wide remarks"},
    "line": {"type": ["integer", "null"], "description": "line number in the file at head (side=new) or base (side=old)"},
    "side": {"type": "string", "enum": ["new", "old"]},
    "title": {"type": "string", "description": "one-line summary"},
    "body": {"type": "string", "description": "'<problem>. → <fix>', ready to post to the author"},
    "dropped": {"type": "boolean", "description": "true if verification showed this candidate is not a real issue"},
    "drop_reason": {"type": "string", "description": "why dropped or downgraded; empty otherwise"},
})

PREV_THREAD = _obj({
    "thread_id": {"type": "string"},
    "status": {"type": "string", "enum": ["fixed", "answered", "not_addressed", "disputed"]},
    "comment": {"type": "string", "description": "evidence (commit/line) or assessment of the author's argument"},
})

THREAD_STATUSES = PREV_THREAD["properties"]["status"]["enum"]

_items = {"type": "array", "items": {"type": "string"}}
TICKET = _obj({
    "key": {"type": "string", "description": "ticket key from tickets.json"},
    "done": {**_items, "description": "what the ticket asks that the MR does"},
    "missing": {**_items, "description": "what the ticket asks that the MR does not do"},
    "extra": {**_items, "description": "changes in the MR the ticket does not ask for"},
})


def normalize_tickets(raw, keys: list[str] | None = None) -> list[dict]:
    """Ticket check blocks: string items only, and with `keys` only tickets the agent was given."""
    strs = lambda v: [x for x in v if isinstance(x, str)] if isinstance(v, list) else []
    return [{"key": t["key"], "done": strs(t.get("done")), "missing": strs(t.get("missing")),
             "extra": strs(t.get("extra"))}
            for t in raw if isinstance(t, dict) and isinstance(t.get("key"), str)
            and (keys is None or t["key"] in keys)] if isinstance(raw, list) else []


def normalize(out: dict) -> dict:
    """Coerce agent output to the schema. The CLIs enforce it, but the text fallback does not, and the output is
    steered by MR content (prompt injection): nothing outside the enums/types may reach the DB or the UI."""
    def text(v) -> str:
        return v if isinstance(v, str) else ""

    def finding(f: dict) -> dict:
        line = f.get("line")
        line = line if isinstance(line, int) and not isinstance(line, bool) and line > 0 else None
        file = f.get("file") if isinstance(f.get("file"), str) and f.get("file") else None
        return {"severity": f.get("severity") if f.get("severity") in SEVERITIES else "minor",
                "file": file, "line": line if file else None,
                "side": "old" if f.get("side") == "old" else "new",
                "title": text(f.get("title")), "body": text(f.get("body")),
                "dropped": f.get("dropped") is True, "drop_reason": text(f.get("drop_reason"))}

    return {
        "verdict": out.get("verdict") if out.get("verdict") in VERDICTS else "approve_with_comments",
        "summary": text(out.get("summary")), "architecture": text(out.get("architecture")),
        "previous_threads": [{"thread_id": t["thread_id"], "status": t["status"], "comment": text(t.get("comment"))}
                             for t in out.get("previous_threads") or [] if isinstance(t, dict)
                             and isinstance(t.get("thread_id"), str) and t.get("status") in THREAD_STATUSES],
        "findings": [finding(f) for f in out.get("findings") or [] if isinstance(f, dict)],
        "tickets": normalize_tickets(out.get("tickets")),
    }


REVIEW_SCHEMA = _obj({
    "verdict": {"type": "string", "enum": VERDICTS},
    "summary": {"type": "string", "description": "2-4 sentences for the author"},
    "architecture": {"type": "string", "description": "architecture section; 'Not needed: local fix.' for local fixes"},
    "previous_threads": {"type": "array", "items": PREV_THREAD},
    "findings": {"type": "array", "items": FINDING},
    "tickets": {"type": "array", "items": TICKET, "description": "one per ticket in tickets.json; [] if none"},
})
