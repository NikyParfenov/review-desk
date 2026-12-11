"""Runs a review agent (Claude Code or Codex CLI, on the user's subscription login) as a subprocess.

Boundaries enforced here, not by the prompt:
- cwd is a throwaway worktree; the agent may read, not write (Claude: dontAsk + allowlist; Codex: read-only sandbox)
- no network for shell commands (Claude: sandbox with no allowed domains; Codex: read-only sandbox has none)
- no GitLab/GitHub tokens in the environment
- Claude loads only the MCP servers named in settings (--strict-mcp-config); skills and subagents stay available
- Claude ignores .claude/ settings inside the reviewed code (--setting-sources user): an MR could otherwise add a
  hook that runs outside the sandbox as this user, with network and Keychain access
- Claude gets none of the user's plugins except `claude.review_plugins` and the repo's review skill (see skills.py)
"""
import asyncio
import json
import os
import re
import shutil
import signal
from pathlib import Path

from .schema import REVIEW_SCHEMA, normalize
from .skills import plugin_overrides

READ_TOOLS = [
    "Read", "Grep", "Glob", "Agent", "Task", "Skill", "TodoWrite",
    "Bash(git show:*)", "Bash(git diff:*)", "Bash(git log:*)", "Bash(git blame:*)", "Bash(git grep:*)",
    "Bash(git ls-files:*)", "Bash(ls:*)", "Bash(rg:*)", "Bash(wc:*)",
]
DENY_TOOLS = [
    "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch",
    "Bash(glab:*)", "Bash(gh:*)", "Bash(curl:*)", "Bash(wget:*)", "Bash(git push:*)", "Bash(git checkout:*)",
    "Bash(git switch:*)", "Bash(git reset:*)", "Bash(git commit:*)",
]
SECRET_ENV = re.compile(r"(TOKEN|SECRET|PASSWORD|^GITLAB_|^GITHUB_|^GH_|^GLAB_|^CI_)", re.I)


BACKENDS = ("claude", "codex")


class AgentError(Exception):
    pass


# where the installers put the CLIs: a server started outside a login shell (IDE, launchd) often lacks them on PATH
FALLBACK_BIN_DIRS = ["~/.local/bin", "~/.claude/local", "/opt/homebrew/bin", "/usr/local/bin", "~/.npm-global/bin"]
# Claude installed with the desktop app only: its CLI lives in a folder named after the version, so no fixed path
DESKTOP_CLAUDE_GLOB = "~/Library/Application Support/Claude/claude-code/*/*/claude.app/Contents/MacOS/claude"


def _version_key(path: str) -> tuple:
    v = Path(path).parents[4].name  # .../claude-code/<version>/<build>/claude.app/Contents/MacOS/claude
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v))


def _desktop_claude() -> str | None:
    if not DESKTOP_CLAUDE_GLOB:
        return None
    import glob
    found = [p for p in glob.glob(os.path.expanduser(DESKTOP_CLAUDE_GLOB)) if os.access(p, os.X_OK)]
    return max(found, key=_version_key) if found else None


def resolve_bin(name: str) -> str | None:
    """The CLI to run: `bin` from settings ("claude", a full path, or ~/...), found on PATH or in an install dir."""
    name = os.path.expanduser(name)
    found = shutil.which(name)
    if found or os.sep in name:
        return found
    for d in FALLBACK_BIN_DIRS:
        p = os.path.join(os.path.expanduser(d), name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return _desktop_claude() if name == "claude" else None


def available_backends(settings: dict) -> list[str]:
    """Backends whose CLI is installed on this machine (either may be missing)."""
    return [b for b in BACKENDS if resolve_bin(settings[b]["bin"])]


def pick_backend(requested: str | None, settings: dict) -> str:
    avail = available_backends(settings)
    if not avail:
        raise AgentError("neither `claude` nor `codex` CLI found: on PATH, in ~/.local/bin and the like, in the Claude desktop app, or at `bin` in config.json")
    if requested:
        if requested not in avail:
            raise AgentError(f"`{settings[requested]['bin'] if requested in BACKENDS else requested}` is not installed")
        return requested
    default = settings.get("default_backend")
    return default if default in avail else avail[0]


def agent_env() -> dict:
    return {k: v for k, v in os.environ.items() if not SECRET_ENV.search(k)}


def claude_cmd(settings: dict, run_dir: Path, skill: str = "") -> list[str]:
    c = settings["claude"]
    run_settings = {
        "sandbox": {"enabled": True, "autoAllowBashIfSandboxed": False,
                    "network": {"allowedDomains": c.get("allowed_domains") or []}},
        "permissions": {"deny": DENY_TOOLS},
        "enabledPlugins": plugin_overrides(c.get("review_plugins") or [], skill),
    }
    (run_dir / "claude-settings.json").write_text(json.dumps(run_settings, indent=1))
    # stream-json: same final result line as json, plus every tool call (incl. subagents) for the run log
    cmd = [resolve_bin(c["bin"]) or c["bin"], "-p", "--output-format", "stream-json", "--verbose",
           "--json-schema", json.dumps(REVIEW_SCHEMA),
           "--permission-mode", "dontAsk",
           "--allowedTools", ",".join(READ_TOOLS + list(c.get("extra_allowed_tools") or [])),
           "--disallowedTools", ",".join(DENY_TOOLS),
           "--settings", str(run_dir / "claude-settings.json"),
           "--setting-sources", "user",  # never project/local settings from the MR's code (hooks, plugins, env)
           "--strict-mcp-config"]
    if c.get("mcp_config"):
        cmd += ["--mcp-config", str(Path(c["mcp_config"]).expanduser())]
    if c.get("model"):
        cmd += ["--model", c["model"]]
    return cmd


def codex_cmd(settings: dict, run_dir: Path, workdir: Path) -> list[str]:
    c = settings["codex"]
    (run_dir / "schema.json").write_text(json.dumps(REVIEW_SCHEMA))
    cmd = [resolve_bin(c["bin"]) or c["bin"], "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--color", "never",
           "-C", str(workdir), "--output-schema", str(run_dir / "schema.json"),
           "-o", str(run_dir / "codex-last-message.json")]
    if c.get("model"):
        cmd += ["-m", c["model"]]
    for o in c.get("config_overrides") or []:
        cmd += ["-c", o]
    return cmd + ["-"]  # prompt from stdin


def _json_from_text(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise AgentError("agent returned no JSON")
    return json.loads(text[start:end + 1])


def claude_events(stdout: str) -> list[dict]:
    events = []
    for line in stdout.splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def claude_activity(events: list[dict]) -> dict:
    """What the agent actually used: tool call counts, skills it invoked, plugins it had."""
    tools: dict[str, int] = {}
    skills: list[str] = []
    plugins: list[str] = []
    for e in events:
        if e.get("type") == "system" and e.get("subtype") == "init":
            plugins = [p.get("name", "") for p in e.get("plugins") or []]
        if e.get("type") != "assistant":
            continue
        for block in (e.get("message") or {}).get("content") or []:
            if block.get("type") != "tool_use" or block.get("name") == "StructuredOutput":  # how the JSON is returned
                continue
            tools[block["name"]] = tools.get(block["name"], 0) + 1
            if block["name"] == "Skill":
                name = (block.get("input") or {}).get("skill") or (block.get("input") or {}).get("command")
                if name and name not in skills:
                    skills.append(name)
    return {"tools": tools, "skills": skills, "plugins": plugins}


def parse_claude(stdout: str) -> dict:
    results = [e for e in claude_events(stdout) if e.get("type") == "result"]
    if not results:
        raise AgentError(f"claude output has no result: {stdout[-500:]}")
    wrapper = results[-1]
    if wrapper.get("is_error"):
        raise AgentError(f"claude error: {wrapper.get('result') or wrapper.get('subtype')}")
    if isinstance(wrapper.get("structured_output"), dict):
        return wrapper["structured_output"]
    return _json_from_text(wrapper.get("result") or "")


def skill_used(skill: str, used: list[str]) -> bool:
    """"code-review:code-review" matches "code-review:code-review" and a bare "code-review" call, and vice versa."""
    tail = skill.split(":")[-1]
    return any(u == skill or u.split(":")[-1] == tail for u in used)


async def run_agent(backend: str, prompt: str, workdir: Path, run_dir: Path, settings: dict, skill: str = "") -> dict:
    """Returns the agent's JSON plus `agent_run`: requested skill, whether it was used, tools and plugins (Claude)."""
    cmd = claude_cmd(settings, run_dir, skill) if backend == "claude" else codex_cmd(settings, run_dir, workdir)
    (run_dir / "prompt.md").write_text(prompt)
    (run_dir / "cmd.json").write_text(json.dumps(cmd, indent=1))
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=workdir, env=agent_env(), start_new_session=True,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(prompt.encode()), settings["run_timeout_sec"])
    except (asyncio.TimeoutError, asyncio.CancelledError):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        raise
    stdout, stderr = out.decode(errors="replace"), err.decode(errors="replace")
    (run_dir / "stdout.txt").write_text(stdout)
    (run_dir / "stderr.txt").write_text(stderr)
    if backend == "claude":
        if proc.returncode and not stdout.strip():
            raise AgentError(f"claude exited {proc.returncode}: {stderr[-800:]}")
        out = normalize(parse_claude(stdout))
        act = claude_activity(claude_events(stdout))
        (run_dir / "activity.json").write_text(json.dumps(act, indent=1))
        out["agent_run"] = {"skill": skill, "skill_used": skill_used(skill, act["skills"]) if skill else None, **act}
        return out
    if proc.returncode:
        raise AgentError(f"codex exited {proc.returncode}: {stderr[-800:]}")
    last = run_dir / "codex-last-message.json"
    out = normalize(_json_from_text(last.read_text() if last.exists() else stdout))
    out["agent_run"] = {"skill": skill, "skill_used": None}  # codex exec output does not show skill use
    return out
