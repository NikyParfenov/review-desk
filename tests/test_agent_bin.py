"""Finding the agent CLI: a server started outside a login shell (IDE, launchd) often lacks ~/.local/bin on PATH."""
import os

from review_desk.agents import runner


def _exe(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return str(path)


def test_found_on_path(tmp_path, monkeypatch):
    exe = _exe(tmp_path / "bin" / "claude")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(runner, "FALLBACK_BIN_DIRS", [])
    assert runner.resolve_bin("claude") == exe


def test_found_in_a_standard_install_dir_off_path(tmp_path, monkeypatch):
    exe = _exe(tmp_path / "home" / ".local" / "bin" / "claude")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(runner, "FALLBACK_BIN_DIRS", [str(tmp_path / "nothing"), str(tmp_path / "home" / ".local" / "bin")])
    assert runner.resolve_bin("claude") == exe


def test_tilde_is_expanded(tmp_path, monkeypatch):
    exe = _exe(tmp_path / "home" / ".local" / "bin" / "claude")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert runner.resolve_bin("~/.local/bin/claude") == exe


def test_missing_is_none(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(runner, "FALLBACK_BIN_DIRS", [str(tmp_path)])
    assert runner.resolve_bin("claude") is None
    assert runner.available_backends({"claude": {"bin": "claude"}, "codex": {"bin": "codex"}}) == []


def test_the_command_runs_what_was_found(tmp_path, monkeypatch):
    exe = _exe(tmp_path / "home" / ".local" / "bin" / "claude")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(runner, "FALLBACK_BIN_DIRS", [os.path.dirname(exe)])
    from review_desk import config
    assert runner.claude_cmd(config.DEFAULTS, tmp_path)[0] == exe


def _desktop(home, version, build="abc"):
    return _exe(home / "Library/Application Support/Claude/claude-code" / version / build / "claude.app/Contents/MacOS/claude")


def test_claude_of_the_desktop_app_newest_version(tmp_path, monkeypatch):
    """Installed with the Claude desktop app only: its CLI sits in a versioned folder that changes on update."""
    home = tmp_path / "home"
    _desktop(home, "2.1.99")
    new = _desktop(home, "2.1.341")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(runner, "DESKTOP_CLAUDE_GLOB",
                        "~/Library/Application Support/Claude/claude-code/*/*/claude.app/Contents/MacOS/claude")
    assert runner.resolve_bin("claude") == new
    assert runner.resolve_bin("codex") is None  # the desktop app carries only claude


def test_path_wins_over_the_desktop_app(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _desktop(home, "2.1.341")
    exe = _exe(tmp_path / "bin" / "claude")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(runner, "DESKTOP_CLAUDE_GLOB",
                        "~/Library/Application Support/Claude/claude-code/*/*/claude.app/Contents/MacOS/claude")
    assert runner.resolve_bin("claude") == exe
