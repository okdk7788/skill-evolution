#!/usr/bin/env python3
"""Skill OUTCOME telemetry store for the skill-evolution companion plugin.

The sibling self-improving-skills plugin records *how often* each learned skill
is used (use/view/patch counts in skill_usage.json). What it does NOT record is
*whether the skill actually worked* — the success/failure signal that Hermes'
GEPA loop treats as its reward. This store adds exactly that missing axis, as a
separate sidecar so it never touches the other plugin's file:

    ~/.claude/self-improve/skill_outcomes.json
    {
      "_meta": {
        "offsets": { "<session_id>": {"o": <rows processed>, "t": "<iso>"} }
      },
      "<skill-name>": {
        "success_count": int,
        "failure_count": int,
        "last_outcome": "success" | "failure" | null,
        "last_outcome_at": iso | null,
        "first_seen_at": iso,
        "optimized_at": iso | null,          # set by /optimize-skill
        "optimized_from": {"success": int, "failure": int} | null
      }, ...
    }

All writes are atomic (tempfile + os.replace) under an advisory flock, mirroring
usage_store.py so concurrent Stop hooks from parallel sessions can't clobber each
other. Every public function is best-effort and must never raise into a hook.
"""

import json
import os
import sys
import tempfile
from datetime import datetime, timezone

try:
    import fcntl  # POSIX. Absent on Windows -> degrade to no-lock.
except Exception:  # pragma: no cover
    fcntl = None

STATE_DIR = os.path.expanduser("~/.claude/self-improve")
STORE_PATH = os.path.join(STATE_DIR, "skill_outcomes.json")
LOCK_PATH = os.path.join(STATE_DIR, "skill_outcomes.lock")

# Bound the per-session offset map so it can't grow unbounded (same policy as
# usage_store).
META_MAX_ENTRIES = 100
META_MAX_AGE_DAYS = 30

KINDS = ("success", "failure")


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def empty_record(first_seen_at=None):
    return {
        "success_count": 0,
        "failure_count": 0,
        "last_outcome": None,
        "last_outcome_at": None,
        "first_seen_at": first_seen_at or now_iso(),
        "optimized_at": None,
        "optimized_from": None,
    }


def _ensure_dir():
    os.makedirs(STATE_DIR, exist_ok=True)


class _Lock:
    """Advisory file lock; no-op if fcntl is unavailable."""

    def __init__(self):
        self._fh = None

    def __enter__(self):
        if fcntl is None:
            return self
        try:
            _ensure_dir()
            self._fh = open(LOCK_PATH, "w")
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX)
        except Exception:
            self._fh = None
        return self

    def __exit__(self, *exc):
        if self._fh is not None and fcntl is not None:
            try:
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
                self._fh.close()
            except Exception:
                pass
        return False


def load():
    try:
        with open(STORE_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save(data):
    _ensure_dir()
    fd, tmp = tempfile.mkstemp(dir=STATE_DIR, prefix=".skill_outcomes.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, STORE_PATH)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass


def _records(data):
    for k, v in data.items():
        if k == "_meta" or not isinstance(v, dict):
            continue
        yield k, v


def _parse_ts(value, fallback):
    try:
        ts = datetime.fromisoformat(str(value))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts
    except Exception:
        return fallback


def _prune_offsets(m):
    now = datetime.now(timezone.utc)
    norm = {}
    for sid, v in m.items():
        if isinstance(v, dict):
            norm[sid] = v
        elif isinstance(v, int):
            norm[sid] = {"o": v, "t": now_iso()}
    kept = {sid: v for sid, v in norm.items()
            if (now - _parse_ts(v.get("t"), now)).days < META_MAX_AGE_DAYS}
    if len(kept) > META_MAX_ENTRIES:
        oldest = datetime.min.replace(tzinfo=timezone.utc)
        newest = sorted(kept.items(),
                        key=lambda kv: _parse_ts(kv[1].get("t"), oldest),
                        reverse=True)
        kept = dict(newest[:META_MAX_ENTRIES])
    return kept


def get_offset(session_id):
    v = load().get("_meta", {}).get("offsets", {}).get(session_id, 0)
    if isinstance(v, dict):
        v = v.get("o", 0)
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def apply_events(events, session_id=None, new_offset=None):
    """Apply a batch of (skill_name, outcome) events atomically.

    `outcome` in {"success", "failure"}. Seeds a record the first time a skill is
    seen. Records the session's processed transcript offset so the next Stop pass
    only scans new lines (dedupe)."""
    if not events and new_offset is None:
        return
    with _Lock():
        data = load()
        ts = now_iso()
        for name, outcome in events:
            if not name or outcome not in KINDS:
                continue
            rec = data.get(name)
            if not isinstance(rec, dict):
                rec = empty_record(first_seen_at=ts)
                data[name] = rec
            key = "success_count" if outcome == "success" else "failure_count"
            rec[key] = int(rec.get(key, 0)) + 1
            rec["last_outcome"] = outcome
            rec["last_outcome_at"] = ts
        if session_id is not None and new_offset is not None:
            meta = data.setdefault("_meta", {})
            offsets = _prune_offsets(meta.get("offsets") or {})
            offsets[session_id] = {"o": int(new_offset), "t": now_iso()}
            meta["offsets"] = offsets
        _save(data)


def mark_optimized(name):
    """Record that /optimize-skill just rewrote this skill. Snapshots the
    pre-optimization tallies into `optimized_from` so we can later show whether
    the optimization actually moved the failure rate."""
    if not name:
        return
    with _Lock():
        data = load()
        rec = data.get(name)
        if not isinstance(rec, dict):
            rec = empty_record()
            data[name] = rec
        rec["optimized_at"] = now_iso()
        rec["optimized_from"] = {
            "success": int(rec.get("success_count", 0)),
            "failure": int(rec.get("failure_count", 0)),
        }
        _save(data)


def all_records():
    return {n: r for n, r in _records(load())}


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "dump":
        print(json.dumps(load(), ensure_ascii=False, indent=2))
    elif len(args) >= 2 and args[0] == "optimized":
        mark_optimized(args[1])
        print("marked optimized:", args[1])
    else:
        print("usage: outcome_store.py [dump | optimized <name>]")
