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

REVIEW_SCHEMA = _obj({
    "verdict": {"type": "string", "enum": VERDICTS},
    "summary": {"type": "string", "description": "2-4 sentences for the author"},
    "architecture": {"type": "string", "description": "architecture section; 'Not needed: local fix.' for local fixes"},
    "previous_threads": {"type": "array", "items": PREV_THREAD},
    "findings": {"type": "array", "items": FINDING},
})
