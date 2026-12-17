"""SQLite storage: repos, cached MR state, reviews and their findings."""
import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS repos (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  project TEXT NOT NULL DEFAULT '',      -- grouping label in the UI, e.g. a client or team
  provider TEXT NOT NULL DEFAULT 'gitlab',
  base_url TEXT NOT NULL,                -- https://gitlab.example.com
  path TEXT NOT NULL,                    -- group/project
  git_url TEXT NOT NULL DEFAULT '',      -- clone URL; empty = https URL built from base_url+path
  backend TEXT NOT NULL DEFAULT '',      -- claude | codex | '' (settings default)
  instructions TEXT NOT NULL DEFAULT '', -- repo-specific review rules appended to the prompt
  skill TEXT NOT NULL DEFAULT '',        -- default review skill for Claude runs ('' = built-in method only)
  codex_skill TEXT NOT NULL DEFAULT '',  -- default review skill for Codex runs (its own skills, not Claude's)
  jira_url TEXT NOT NULL DEFAULT '',     -- Jira Cloud site; '' = no ticket check. Token: Keychain jira:<site>:<email>
  jira_email TEXT NOT NULL DEFAULT '',
  jira_keys TEXT NOT NULL DEFAULT '',    -- "ABC, DEF": only these projects' keys count as tickets; '' = any
  all_mrs INTEGER NOT NULL DEFAULT 0,    -- 1 = list every open MR, not only those where I am a reviewer
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mrs (
  repo_id INTEGER NOT NULL,
  iid INTEGER NOT NULL,
  state TEXT NOT NULL,                   -- JSON from state.mr_state
  updated_at REAL NOT NULL,
  PRIMARY KEY (repo_id, iid)
);
CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY,
  repo_id INTEGER NOT NULL,
  iid INTEGER NOT NULL,
  head_sha TEXT NOT NULL,
  mode TEXT NOT NULL,
  backend TEXT NOT NULL,
  skill TEXT NOT NULL DEFAULT '',        -- review skill this run followed ('' = built-in)
  status TEXT NOT NULL,                  -- queued | running | done | failed
  result TEXT,                           -- JSON: verdict, summaries, previous_threads, architecture
  error TEXT,
  run_dir TEXT,
  created_at REAL NOT NULL,
  finished_at REAL,
  verdict_url TEXT NOT NULL DEFAULT '',  -- the GitLab note that carried the verdict + summary ('' = not posted)
  resolve_choice TEXT NOT NULL DEFAULT '' -- JSON {thread_id: bool}: the user's Resolve ticks ('' = the defaults)
);
CREATE TABLE IF NOT EXISTS findings (
  id INTEGER PRIMARY KEY,
  review_id INTEGER NOT NULL,
  severity TEXT NOT NULL,
  file TEXT,
  line INTEGER,
  side TEXT NOT NULL DEFAULT 'new',
  title TEXT NOT NULL DEFAULT '',
  body_ru TEXT NOT NULL DEFAULT '',     -- legacy, unused
  body_en TEXT NOT NULL DEFAULT '',     -- comment text posted to GitLab
  dropped INTEGER NOT NULL DEFAULT 0,
  drop_reason TEXT NOT NULL DEFAULT '',
  selected INTEGER NOT NULL DEFAULT 0,
  post_mode TEXT NOT NULL DEFAULT 'inline', -- inline | general
  posted_url TEXT,
  post_error TEXT
);
"""

REPO_FIELDS = ("name", "project", "provider", "base_url", "path", "git_url", "backend", "instructions", "skill",
               "codex_skill", "jira_url", "jira_email", "jira_keys", "all_mrs")
FINDING_EDITABLE = ("severity", "body_en", "selected", "post_mode", "file", "line", "side")


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)
            for table, col in (("repos", "skill"), ("repos", "codex_skill"), ("repos", "jira_url"),  # older DBs
                               ("repos", "jira_email"), ("repos", "jira_keys"), ("reviews", "skill"),
                               ("reviews", "verdict_url"), ("reviews", "resolve_choice")):
                if col not in {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            if "all_mrs" not in {r["name"] for r in self.db.execute("PRAGMA table_info(repos)")}:
                self.db.execute("ALTER TABLE repos ADD COLUMN all_mrs INTEGER NOT NULL DEFAULT 0")
            # a server restart kills running agent processes
            self.db.execute(
                "UPDATE reviews SET status='failed', error='interrupted by restart', finished_at=? "
                "WHERE status IN ('queued','running')", (time.time(),))
            self.db.commit()

    def _q(self, sql, args=()) -> list[sqlite3.Row]:
        """Run one statement and return its rows. They are read under the lock: threads share this connection, and a
        cursor read outside it mixes with the same query running in another thread (wrong rows, IndexError)."""
        with self.lock:
            rows = self.db.execute(sql, args).fetchall()
            self.db.commit()
            return rows

    def _one(self, sql, args=()) -> sqlite3.Row | None:
        return next(iter(self._q(sql, args)), None)

    def _insert(self, sql, args=()) -> int:
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return int(cur.lastrowid or 0)

    # repos
    def add_repo(self, data: dict) -> int:
        cols = [f for f in REPO_FIELDS if f in data]
        return self._insert(
            f"INSERT INTO repos ({', '.join(cols)}, created_at) VALUES ({', '.join('?' * len(cols))}, ?)",
            [data[c] for c in cols] + [time.time()])

    def update_repo(self, repo_id: int, data: dict):
        cols = [f for f in REPO_FIELDS if f in data]
        if cols:
            self._q(f"UPDATE repos SET {', '.join(c + '=?' for c in cols)} WHERE id=?",
                    [data[c] for c in cols] + [repo_id])

    def delete_repo(self, repo_id: int):
        self._q("DELETE FROM repos WHERE id=?", (repo_id,))
        self._q("DELETE FROM mrs WHERE repo_id=?", (repo_id,))

    def repos(self) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM repos ORDER BY project, name")]

    def repo(self, repo_id: int) -> dict | None:
        r = self._one("SELECT * FROM repos WHERE id=?", (repo_id,))
        return dict(r) if r else None

    # cached MR state
    def replace_mrs(self, repo_id: int, states: list[dict]):
        with self.lock:
            self.db.execute("DELETE FROM mrs WHERE repo_id=?", (repo_id,))
            self.db.executemany(
                "INSERT INTO mrs (repo_id, iid, state, updated_at) VALUES (?, ?, ?, ?)",
                [(repo_id, s["iid"], json.dumps(s), time.time()) for s in states])
            self.db.commit()

    def put_mr(self, repo_id: int, state: dict):
        self._q("INSERT OR REPLACE INTO mrs (repo_id, iid, state, updated_at) VALUES (?, ?, ?, ?)",
                (repo_id, state["iid"], json.dumps(state), time.time()))

    def mrs_refreshed_at(self, repo_id: int) -> float | None:
        """When the repo's MR list was last written (survives restarts; None for a repo with no MRs yet)."""
        r = self._one("SELECT MAX(updated_at) AS t FROM mrs WHERE repo_id=?", (repo_id,))
        return r["t"] if r else None

    def mrs(self, repo_id: int) -> list[dict]:
        return [json.loads(r["state"]) for r in
                self._q("SELECT state FROM mrs WHERE repo_id=? ORDER BY iid DESC", (repo_id,))]

    def mr(self, repo_id: int, iid: int) -> dict | None:
        r = self._one("SELECT state FROM mrs WHERE repo_id=? AND iid=?", (repo_id, iid))
        return json.loads(r["state"]) if r else None

    # reviews
    def add_review(self, repo_id, iid, head_sha, mode, backend, skill="") -> int:
        return self._insert(
            "INSERT INTO reviews (repo_id, iid, head_sha, mode, backend, skill, status, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (repo_id, iid, head_sha, mode, backend, skill, "queued", time.time()))

    def set_review(self, review_id: int, **fields):
        if "result" in fields and not isinstance(fields["result"], (str, type(None))):
            fields["result"] = json.dumps(fields["result"], ensure_ascii=False)
        if fields.get("status") in ("done", "failed"):
            fields["finished_at"] = time.time()
        self._q(f"UPDATE reviews SET {', '.join(k + '=?' for k in fields)} WHERE id=?",
                [*fields.values(), review_id])

    def review(self, review_id: int) -> dict | None:
        r = self._one("SELECT * FROM reviews WHERE id=?", (review_id,))
        return self._review_dict(r) if r else None

    def latest_reviews(self) -> dict[tuple[int, int], dict]:
        rows = self._q("SELECT * FROM reviews WHERE id IN (SELECT MAX(id) FROM reviews GROUP BY repo_id, iid)")
        return {(r["repo_id"], r["iid"]): self._review_dict(r) for r in rows}

    def latest_done_review(self, repo_id: int, iid: int) -> dict | None:
        r = self._one("SELECT * FROM reviews WHERE repo_id=? AND iid=? AND status='done' ORDER BY id DESC LIMIT 1",
                    (repo_id, iid))
        return self._review_dict(r) if r else None

    def _review_dict(self, r) -> dict:
        d = dict(r)
        d["result"] = json.loads(d["result"]) if d["result"] else None
        d["resolve_choice"] = json.loads(d.get("resolve_choice") or "{}")
        if (d["result"] or {}).get("verdict") == "approve_with_comments":  # before the verdict became binary
            d["result"]["verdict"] = "request_changes"
        return d

    # findings
    def add_findings(self, review_id: int, findings: list[dict]):
        with self.lock:
            for f in findings:
                self.db.execute(
                    "INSERT INTO findings (review_id, severity, file, line, side, title, body_ru, body_en, dropped,"
                    " drop_reason, selected, post_mode) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (review_id, f["severity"], f.get("file"), f.get("line"), f.get("side") or "new", f.get("title", ""),
                     "", f.get("body") or f.get("body_en", ""), int(bool(f.get("dropped"))),
                     f.get("drop_reason") or f.get("drop_reason_ru", ""),
                     int(not f.get("dropped")), "inline" if f.get("file") and f.get("line") else "general"))
            self.db.commit()

    def findings(self, review_id: int) -> list[dict]:
        order = "CASE severity WHEN 'critical' THEN 0 WHEN 'important' THEN 1 ELSE 2 END, id"
        return [dict(r) for r in self._q(f"SELECT * FROM findings WHERE review_id=? ORDER BY {order}", (review_id,))]

    def finding(self, finding_id: int) -> dict | None:
        r = self._one("SELECT * FROM findings WHERE id=?", (finding_id,))
        return dict(r) if r else None

    def update_finding(self, finding_id: int, data: dict):
        data = {k: v for k, v in data.items() if k in FINDING_EDITABLE or k in ("posted_url", "post_error")}
        if data:
            self._q(f"UPDATE findings SET {', '.join(k + '=?' for k in data)} WHERE id=?", [*data.values(), finding_id])
