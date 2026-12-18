"""Paths and user settings. Settings live in ~/.review-desk/config.json (created with defaults)."""
import copy
import json
import os
from pathlib import Path

DEFAULT_HOME = Path.home() / ".review-desk"
HOME = Path(os.environ.get("REVIEW_DESK_HOME", DEFAULT_HOME))
DB_PATH = HOME / "review-desk.sqlite3"
REPOS_DIR = HOME / "repos"  # bare cache clones, one per repo
RUNS_DIR = HOME / "runs"  # per-review run dirs: context, prompt, agent output, logs
CONFIG_PATH = HOME / "config.json"

DEFAULTS = {
    # how many agent runs at once (across all MRs); each is a separate claude/codex process
    "concurrency": 5,
    "run_timeout_sec": 1800,
    # merged MRs shown by default: last N days (the UI switches 3/5/7/14/30; GitLab is read for max(14, N)); 0 = off
    "merged_days": 5,
    # re-read GitLab every N minutes while the dashboard tab is open and visible (5 / 15 / 30); 0 = only by hand.
    # Only MRs that changed since the last read are read in full; reviews are never started by it.
    "auto_refresh_min": 15,
    "default_backend": "claude",
    # your own review rules, added to the prompt of every review (edited in the UI: Settings)
    "review_rules": "",
    # closes every general comment you publish (edited in the UI: Settings); "" = none
    "signature": "",
    # Line comments mode: also post the verdict and summary as a general comment. One message always has them
    "verdict_with_lines": False,
    "claude": {
        "bin": "claude",
        "model": None,
        # MCP servers the review agent may use (path to an mcp.json). None = no MCP servers at all.
        "mcp_config": None,
        # tools added to the built-in allowlist, e.g. ["mcp__context7__*"]
        "extra_allowed_tools": [],
        # network domains sandboxed Bash may reach; empty = no network
        "allowed_domains": [],
        # your Claude Code plugins that review runs keep (ids or names, e.g. ["security-guidance"]); the rest are off
        # in reviews. The plugin of a repo's "Review skill" is kept automatically.
        "review_plugins": [],
    },
    "codex": {
        "bin": "codex",
        "model": None,
        # extra `-c key=value` overrides, e.g. MCP servers: ["mcp_servers.docs.command=\"...\""]
        "config_overrides": [],
    },
}


def _merge(base, over):
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def load_settings():
    HOME.mkdir(parents=True, exist_ok=True)
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULTS, indent=2))
        return copy.deepcopy(DEFAULTS)  # callers may mutate their settings; DEFAULTS must stay pristine
    return _merge(copy.deepcopy(DEFAULTS), json.loads(CONFIG_PATH.read_text()))


def save_settings(patch: dict):
    """Write top-level keys into config.json, keeping everything else the user put there."""
    HOME.mkdir(parents=True, exist_ok=True)
    cur = json.loads(CONFIG_PATH.read_text()) if CONFIG_PATH.exists() else copy.deepcopy(DEFAULTS)
    cur.update(patch)
    CONFIG_PATH.write_text(json.dumps(cur, indent=2))


def ensure_dirs():
    for d in (HOME, REPOS_DIR, RUNS_DIR):
        d.mkdir(parents=True, exist_ok=True)
