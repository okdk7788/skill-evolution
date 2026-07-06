#!/usr/bin/env python3
"""Stop-hook OUTCOME capturer for the skill-evolution companion plugin.

Reads the Claude Code Stop-hook payload on stdin and, for every learned skill
used since this session's last processed offset, records whether the work that
followed the skill's use looked like a SUCCESS or a FAILURE. This is the reward
signal Hermes' GEPA loop optimizes against — the axis skill_usage.json (use/view/
patch) does not capture.

This hook is a PURE RECORDER: it never emits a Stop decision (prints nothing) so
it can never interfere with the self-improving-skills plugin's own Stop hook
(which owns the block/approve nudge). Side-effect only. Fails safe to silent on
ANY error.

Attribution heuristic (deliberately coarse but honest — a "did it work?" signal,
not a proof of causation):

  * A learned skill is "used" when the `Skill` tool is invoked with its name
    (namespace prefix stripped), matching a directory under ~/.claude/skills.
  * Within the newly-scanned rows, we look only AFTER the first learned-skill use
    for failure signals:
      - a tool_result with is_error == true, OR
      - a following *user* message (real text, not a tool_result) that matches a
        correction pattern (KO/EN), e.g. "틀렸", "다시", "that's wrong", "doesn't work".
  * If any failure signal is seen after the skill use -> failure, else success.
    The outcome is attributed to every learned skill used in the window.

Transcript shape is the REAL Claude Code project transcript (same as the one
analyze_turn.py parses): assistant rows carry message.content[] tool_use blocks;
user rows carry either a string, a text block, or tool_result blocks.
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import outcome_store
except Exception:
    outcome_store = None

SKILLS_DIR = os.path.expanduser("~/.claude/skills")

# Correction cues in a following user turn. Conservative multi-char patterns to
# avoid firing on an innocuous "no". Korean + English.
_CORRECTION_RE = re.compile(
    r"(틀렸|틀린|틀리게|잘못|아니라|아닌데|아니야|아니에요|이게\s*아|그게\s*아|"
    r"다시\s*(해|해줘|시도|해봐)|왜\s*안|안\s*(돼|됐|되)|failed\s*again|"
    r"that'?s\s+(wrong|not)|not\s+what|incorrect|doesn'?t\s+work|didn'?t\s+work|"
    r"still\s+(failing|broken|not)|try\s+again|broke\b|is\s+broken)",
    re.IGNORECASE,
)


def _learned_skill_names():
    names = set()
    try:
        for entry in os.listdir(SKILLS_DIR):
            if entry.startswith("."):
                continue
            if os.path.isfile(os.path.join(SKILLS_DIR, entry, "SKILL.md")):
                names.add(entry)
    except Exception:
        pass
    return names


def _tool_uses(row):
    """Yield tool_use blocks from an assistant row (real transcript shape)."""
    if not isinstance(row, dict) or row.get("type") != "assistant":
        return
    msg = row.get("message")
    if not isinstance(msg, dict):
        return
    content = msg.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                yield block


def _tool_results(row):
    """Yield tool_result blocks from a user row (results are delivered as user
    rows in the Claude Code transcript)."""
    if not isinstance(row, dict) or row.get("type") != "user":
        return
    msg = row.get("message")
    if not isinstance(msg, dict):
        return
    content = msg.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                yield block


def _user_text(row):
    """Return the human-typed text of a user row, or "" if the row is actually a
    tool_result delivery (which is also typed "user"). We only want real
    corrections, not tool output."""
    if not isinstance(row, dict) or row.get("type") != "user":
        return ""
    msg = row.get("message")
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        # If it contains any tool_result, treat the whole row as tool output.
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return ""
        parts = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                parts.append(str(b.get("text", "")))
        return " ".join(parts)
    return ""


def _result_is_error(block):
    if not isinstance(block, dict):
        return False
    if block.get("is_error") is True:
        return True
    return False


def compute_outcomes(rows, learned):
    """Return {skill_name: "success"|"failure"} for learned skills used in `rows`.

    Pure function (no I/O) so it is directly unit-testable.
    """
    if not learned:
        return {}

    used = []          # ordered list of (index, skill_name)
    first_use_idx = None
    for i, row in enumerate(rows):
        for tu in _tool_uses(row):
            if tu.get("name") != "Skill":
                continue
            raw_inp = tu.get("input")
            inp = raw_inp if isinstance(raw_inp, dict) else {}
            sk = str(inp.get("skill", "")).split(":")[-1]
            if sk in learned:
                used.append((i, sk))
                if first_use_idx is None:
                    first_use_idx = i

    if first_use_idx is None:
        return {}

    # Scan for failure signals strictly AFTER the first learned-skill use.
    failure = False
    for row in rows[first_use_idx + 1:]:
        for tr in _tool_results(row):
            if _result_is_error(tr):
                failure = True
                break
        if failure:
            break
        text = _user_text(row)
        if text and _CORRECTION_RE.search(text):
            failure = True
            break

    verdict = "failure" if failure else "success"
    return {name: verdict for _, name in used}


def main():
    if outcome_store is None:
        return
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        return

    path = payload.get("transcript_path") or ""
    if not path or not os.path.isfile(path):
        return

    rows = []
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return

    session_id = str(payload.get("session_id") or os.path.basename(path))

    offset = 0
    try:
        offset = outcome_store.get_offset(session_id)
    except Exception:
        offset = 0
    if offset < 0 or offset > len(rows):
        offset = 0

    learned = _learned_skill_names()
    window = rows[offset:]
    outcomes = compute_outcomes(window, learned)
    events = [(name, verdict) for name, verdict in outcomes.items()]

    try:
        outcome_store.apply_events(events, session_id, len(rows))
    except Exception:
        pass
    # Print nothing: this hook holds no opinion on the Stop decision.


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Recorder must never break a session.
        pass
