"""Where a line comment sits in GitLab's diff: an added line has only new_line, a removed one only old_line, any other
line (context, or outside every hunk) both, or GitLab answers 400 "line_code can't be blank"."""
from review_desk.gitcache import line_position

DIFF = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -2,3 +2,4 @@ def f():
 a
-b
+B
+C
 d
@@ -20,2 +21,1 @@
-x
 y
"""


def test_added_line_has_only_new_line():
    assert line_position(DIFF, 3, "new") == {"new_line": 3}
    assert line_position(DIFF, 4, "new") == {"new_line": 4}


def test_removed_line_has_only_old_line():
    assert line_position(DIFF, 3, "old") == {"old_line": 3}
    assert line_position(DIFF, 20, "old") == {"old_line": 20}


def test_context_line_has_both():
    assert line_position(DIFF, 2, "new") == {"old_line": 2, "new_line": 2}
    assert line_position(DIFF, 5, "new") == {"old_line": 4, "new_line": 5}
    assert line_position(DIFF, 4, "old") == {"old_line": 4, "new_line": 5}


def test_line_outside_every_hunk_has_both_shifted():
    assert line_position(DIFF, 1, "new") == {"old_line": 1, "new_line": 1}
    assert line_position(DIFF, 10, "new") == {"old_line": 9, "new_line": 10}   # one line added above
    assert line_position(DIFF, 30, "new") == {"old_line": 30, "new_line": 30}  # +1 then -1


def test_no_diff_for_the_file_keeps_the_line():
    assert line_position("", 7, "new") == {"old_line": 7, "new_line": 7}


def test_a_removed_line_that_looks_like_a_header_is_counted():
    d = "--- a/x\n+++ b/x\n@@ -1,3 +1,2 @@\n a\n---- sep\n b\n"
    assert line_position(d, 2, "old") == {"old_line": 2}
    assert line_position(d, 2, "new") == {"old_line": 3, "new_line": 2}
