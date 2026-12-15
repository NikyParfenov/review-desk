"""The one-comment note: numbered findings, with a finding's own lists nested under its number."""
from review_desk.service import general_note


def f(severity, body, file=None, line=None):
    return {"severity": severity, "body_en": body, "file": file, "line": line}


def test_numbers_run_on_across_severities():
    note = general_note([f("minor", "Later."), f("critical", "Boom.", "a.py", 3), f("critical", "Whole MR.")])
    # the blank line matters: in Markdown a list that starts at 3 can't follow a paragraph directly
    assert note == ("🔴 **Critical**\n\n1. `a.py:3` — Boom.\n2. Whole MR.\n\n"
                    "🟡 **Minor**\n\n3. Later.")


def test_own_lists_and_code_stay_inside_the_finding():
    note = general_note([f("minor", "Cases:\n- one\n  - deep\n\n```py\nx = 1\n```"), f("minor", "Next.")])
    assert note == ("🟡 **Minor**\n\n1. Cases:\n   - one\n     - deep\n\n   ```py\n   x = 1\n   ```\n2. Next.")


def test_indent_follows_a_two_digit_number():
    note = general_note([f("minor", "x")] * 9 + [f("minor", "Cases:\n- one")])
    assert note.endswith("10. Cases:\n    - one")
