"""SQLite store for runs, proposals and review decisions.

Idempotency contract (what makes daily re-runs safe):
  * key         = WHAT the proposal is about  (kind + target account / location)
  * fingerprint = the substance of the change (field -> before/after values)
  * A key that was approved/rejected with the SAME fingerprint is never shown
    again. If the source data changes materially (new fingerprint), the item is
    re-opened for review with its previous decision kept in history.
  * A pending proposal that a run no longer produces (someone fixed the CRM by
    hand, the site changed back) is closed as 'obsolete'.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at TEXT, finished_at TEXT, status TEXT,
  n_locations INTEGER, n_accounts INTEGER,
  n_new INTEGER DEFAULT 0, n_refreshed INTEGER DEFAULT 0, n_skipped INTEGER DEFAULT 0,
  n_reopened INTEGER DEFAULT 0, n_obsolete INTEGER DEFAULT 0, message TEXT
);
CREATE TABLE IF NOT EXISTS proposals (
  key TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL,
  kind TEXT, category TEXT, target TEXT, title TEXT, confidence TEXT,
  payload TEXT NOT NULL,            -- full proposal JSON (changes, evidence, ...)
  status TEXT NOT NULL,             -- pending | applied | rejected | failed | obsolete
  first_run INTEGER, last_run INTEGER,
  decided_at TEXT, reviewer_note TEXT, result TEXT,
  history TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS findings (
  run_id INTEGER, id TEXT, category TEXT, summary TEXT, payload TEXT,
  PRIMARY KEY (run_id, id)
);
"""

DECIDED = ("applied", "rejected", "reviewed")   # reviewed = review-only item acknowledged


def _what_changed(old: dict, new: dict) -> list[str]:
    """Human-readable reasons a decided proposal is being re-opened."""
    out = []
    for section in ("changes", "create"):
        o, n = old.get(section) or {}, new.get(section) or {}
        for f in sorted(set(o) | set(n)):
            if o.get(f) != n.get(f):
                out.append(f"{section}.{f}: was {o.get(f)!r}, now {n.get(f)!r}")
    oc = {c["account_id"] for c in old.get("candidates") or []}
    nc = {c["account_id"] for c in new.get("candidates") or []}
    if oc != nc:
        out.append(f"candidate accounts changed: {sorted(oc)} → {sorted(nc)}")
    return out or ["fingerprint changed"]


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def connect(path=None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def start_run(con, n_locations, n_accounts) -> int:
    cur = con.execute("INSERT INTO runs (started_at, status, n_locations, n_accounts) VALUES (?,?,?,?)",
                      (now(), "running", n_locations, n_accounts))
    con.commit()
    return cur.lastrowid


def finish_run(con, run_id, status, message="", **counts):
    sets = ", ".join(f"{k}=?" for k in counts)
    con.execute(f"UPDATE runs SET finished_at=?, status=?, message=?{', ' + sets if sets else ''} WHERE id=?",
                (now(), status, message, *counts.values(), run_id))
    con.commit()


def last_successful_run(con):
    return con.execute("SELECT * FROM runs WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()


def upsert_proposals(con, run_id: int, proposals: list[dict]) -> dict:
    counts = dict(n_new=0, n_refreshed=0, n_skipped=0, n_reopened=0, n_obsolete=0)
    seen = set()
    for p in proposals:
        seen.add(p["key"])
        row = con.execute("SELECT * FROM proposals WHERE key=?", (p["key"],)).fetchone()
        payload = json.dumps(p, default=str)
        if row is None:
            con.execute(
                "INSERT INTO proposals (key, fingerprint, kind, category, target, title, confidence, payload, status, first_run, last_run) "
                "VALUES (?,?,?,?,?,?,?,?, 'pending', ?, ?)",
                (p["key"], p["fingerprint"], p["kind"], p["category"], p["target"], p["title"],
                 p["confidence"], payload, run_id, run_id))
            counts["n_new"] += 1
        elif row["status"] in DECIDED and row["fingerprint"] == p["fingerprint"]:
            con.execute("UPDATE proposals SET last_run=? WHERE key=?", (run_id, p["key"]))
            counts["n_skipped"] += 1          # already decided, nothing changed
        elif row["status"] in DECIDED or row["status"] == "obsolete":
            old = json.loads(row["payload"])
            hist = json.loads(row["history"] or "[]")
            hist.append({"status": row["status"], "decided_at": row["decided_at"],
                         "note": row["reviewer_note"], "fingerprint": row["fingerprint"],
                         "payload": old})
            p = {**p, "reopened_because": {"previous_decision": row["status"],
                                           "decided_at": row["decided_at"],
                                           "what_changed": _what_changed(old, p)}}
            payload = json.dumps(p, default=str)
            con.execute(
                "UPDATE proposals SET fingerprint=?, title=?, confidence=?, payload=?, status='pending', last_run=?, "
                "decided_at=NULL, reviewer_note=NULL, result=NULL, history=? WHERE key=?",
                (p["fingerprint"], p["title"], p["confidence"], payload, run_id, json.dumps(hist), p["key"]))
            counts["n_reopened"] += 1         # source changed materially -> review again
        else:                                  # pending or failed: refresh evidence
            con.execute("UPDATE proposals SET fingerprint=?, title=?, confidence=?, payload=?, last_run=? WHERE key=?",
                        (p["fingerprint"], p["title"], p["confidence"], payload, run_id, p["key"]))
            counts["n_refreshed"] += 1
    for row in con.execute("SELECT key FROM proposals WHERE status IN ('pending','failed')").fetchall():
        if row["key"] not in seen:
            con.execute("UPDATE proposals SET status='obsolete', decided_at=?, reviewer_note=? WHERE key=?",
                        (now(), "No longer produced by the pipeline (source or CRM changed)", row["key"]))
            counts["n_obsolete"] += 1
    con.commit()
    return counts


def save_findings(con, run_id, findings):
    con.executemany("INSERT OR REPLACE INTO findings VALUES (?,?,?,?,?)",
                    [(run_id, f["id"], f["category"], f["summary"], json.dumps(f)) for f in findings])
    con.commit()


def get(con, key):
    return con.execute("SELECT * FROM proposals WHERE key=?", (key,)).fetchone()


def decide(con, key, status, reviewer_note="", result=None):
    con.execute("UPDATE proposals SET status=?, decided_at=?, reviewer_note=?, result=? WHERE key=?",
                (status, now(), reviewer_note, json.dumps(result) if result is not None else None, key))
    con.commit()
