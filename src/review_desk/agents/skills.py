"""Which Claude Code plugins and skills a review run gets.

Default: none of the user's plugins. A review must not change because a plugin was installed for other work, and
plugin hooks (e.g. a SessionStart hook that pushes its own workflow) must not steer it. Plugins stay enabled only if
listed in settings `claude.review_plugins`, or if they hold the review skill chosen for the repo.
The override goes into the run's --settings file as `enabledPlugins`; the user's own Claude Code is not touched.
"""
import json
import os
from pathlib import Path

CLAUDE_HOME = Path.home() / ".claude"
CODEX_HOME = Path.home() / ".codex"
AGENTS_HOME = Path.home() / ".agents"  # skills shared by agents that read ~/.agents/skills (Codex does)


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def installed_plugins(home: Path | None = None) -> dict[str, Path]:
    """Plugin id ("name@marketplace") -> install dir, from Claude Code's own registry."""
    home = home or CLAUDE_HOME
    plugins = _read_json(home / "plugins" / "installed_plugins.json").get("plugins") or {}
    return {pid: Path(entries[0]["installPath"]) for pid, entries in plugins.items()
            if entries and entries[0].get("installPath")}


def user_enabled_plugins(home: Path | None = None) -> list[str]:
    home = home or CLAUDE_HOME
    return [pid for pid, on in (_read_json(home / "settings.json").get("enabledPlugins") or {}).items() if on]


def plugin_name(pid: str) -> str:
    return pid.split("@", 1)[0]


def front_matter(md: Path) -> dict[str, str]:
    """Top-level `key: value` lines of a skill's front matter (first --- block)."""
    try:
        lines = md.read_text(errors="replace").splitlines()
    except OSError:
        return {}
    if not lines or lines[0].strip() != "---":
        return {}
    out = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" in line and not line[0].isspace():
            key, value = line.split(":", 1)
            out[key.strip()] = value.strip().strip("\"'")
    return out


def description(md: Path) -> str:
    return front_matter(md).get("description", "")


def _skill_files(root: Path, depth: int = 4) -> list[Path]:
    """SKILL.md files under root, following symlinked folders (e.g. ~/.agents/skills/superpowers -> elsewhere)."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        if len(Path(dirpath).relative_to(root).parts) >= depth:
            dirnames.clear()
        if "SKILL.md" in filenames:
            found.append(Path(dirpath) / "SKILL.md")
            dirnames.clear()  # a skill's own subfolders hold its resources, not more skills
    return sorted(found)


def list_codex_skills(codex_home: Path | None = None, agents_home: Path | None = None) -> list[dict]:
    """Codex skills, named as Codex knows them (front matter `name`, else the folder name)."""
    codex_home, agents_home = codex_home or CODEX_HOME, agents_home or AGENTS_HOME
    out, seen = [], set()
    for root, group in ((codex_home / "skills", "Codex"), (agents_home / "skills", "~/.agents")):
        for md in _skill_files(root):
            fm = front_matter(md)
            name = fm.get("name") or md.parent.name
            if name in seen:
                continue
            seen.add(name)
            system = ".system" in md.relative_to(root).parts
            out.append({"name": name, "group": f"{group} system" if system else group,
                        "description": fm.get("description", "")})
    return out


def list_skills(home: Path | None = None) -> list[dict]:
    """Skills a review can follow: plugin skills and commands as "plugin:name", personal ones as "name".
    `group` is where the UI lists it: plugin name or "Personal". Skills inside the reviewed code (.claude/skills of the
    MR) are never loaded: the MR author controls them (see --setting-sources in runner.py)."""
    home = home or CLAUDE_HOME
    out = []
    for pid, path in sorted(installed_plugins(home).items()):
        name = plugin_name(pid)
        for md in sorted(path.glob("skills/*/SKILL.md")):
            out.append({"name": f"{name}:{md.parent.name}", "group": name, "description": description(md)})
        for md in sorted(path.glob("commands/*.md")):
            out.append({"name": f"{name}:{md.stem}", "group": name, "description": description(md)})
    for md in sorted((home / "skills").glob("*/SKILL.md")):
        out.append({"name": md.parent.name, "group": "Personal", "description": description(md)})
    return out


def plugin_overrides(keep: list[str], skill: str = "", home: Path | None = None) -> dict[str, bool]:
    """enabledPlugins for a run: every known plugin off, except `keep` (ids or bare names) and the skill's plugin."""
    home = home or CLAUDE_HOME
    keep_set = set(keep or [])
    if ":" in (skill or ""):
        keep_set.add(skill.split(":", 1)[0])
    known = set(installed_plugins(home)) | set(user_enabled_plugins(home))
    return {pid: pid in keep_set or plugin_name(pid) in keep_set for pid in sorted(known)}
