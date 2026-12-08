"""md.js (MR description renderer) run through node: rendering cases and the XSS guarantees."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

MD_JS = Path(__file__).parent.parent / "src" / "review_desk" / "static" / "md.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")
BASE = "https://gitlab.example.com/grp/x"


def render(*texts: str) -> list[str]:
    script = f"const md = require({json.dumps(str(MD_JS))});" \
             f"console.log(JSON.stringify({json.dumps(list(texts))}.map((t) => md(t, {json.dumps(BASE)}))));"
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def test_code_span_inside_link_text():
    [html] = render("[`foo`](http://x.com)")
    assert html == '<p><a href="http://x.com" target="_blank" rel="noopener"><code>foo</code></a></p>'


def test_bare_url_before_code_span():
    [html] = render("https://a.com/`x`")
    assert '<a href="https://a.com/"' in html and "<code>x</code>" in html and "\u0000" not in html


def test_nul_in_source_cannot_reach_the_output():
    [html] = render("a \u00000\u0000 b [`c`](http://x.com)")
    assert "\u0000" not in html and "undefined" not in html


@pytest.mark.parametrize("src", [
    "<script>alert(1)</script>",
    "[x](javascript:alert(1))",
    "[x](JaVaScRiPt:alert(1))",
    "[x](data:text/html,<script>)",
    "![x](javascript:alert(1))",
    '[x](http://a.com" onmouseover="alert(1))',
    "<img src=x onerror=alert(1)>",
    "`<b>` **<i>**",
])
def test_no_markup_from_the_source(src):
    [html] = render(src)
    assert "<script" not in html and "<img" not in html and "<b>" not in html and "<i>" not in html
    assert 'href="javascript' not in html.lower() and 'href="data' not in html and '" onmouseover' not in html  # stays text


def test_relative_links_and_uploads_use_the_project():
    [html] = render("[doc](docs/a.md) ![shot](/uploads/abc/s.png)")
    assert 'href="https://gitlab.example.com/grp/x/docs/a.md"' in html
    assert 'href="https://gitlab.example.com/grp/x/uploads/abc/s.png"' in html and "🖼 shot" in html
