import pytest

from review_desk.agents import runner


@pytest.fixture(autouse=True)
def _no_real_agent_installs(monkeypatch):
    """Tests decide which agent CLIs exist: the machine's own ~/.local/bin or desktop app must not leak in."""
    monkeypatch.setattr(runner, "FALLBACK_BIN_DIRS", [])
    monkeypatch.setattr(runner, "DESKTOP_CLAUDE_GLOB", "")
