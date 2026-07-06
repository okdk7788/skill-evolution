#!/usr/bin/env python3
"""Rank learned skills by how much they'd benefit from optimization.

Joins two sidecars under ~/.claude/self-improve/:
  * skill_usage.json    (self-improving-skills)  -> use_count  (how often used)
  * skill_outcomes.json (skill-evolution)        -> success/failure (did it work)

A good optimization target is a skill that is used a LOT and fails OFTEN — that
is where evolving the SKILL.md buys the most. We score:

    priority = use_weight * failure_rate

where failure_rate is Laplace-smoothed (add-1) so a skill with 1 failure / 1 use
doesn't outrank one with 30 failures / 60 uses, and use_weight = log1p(uses+fails)
so raw frequency matters but doesn't dominate. Skills with no recorded outcomes
yet are listed separately (nothing to optimize against).

CLI:
  evolution_report.py            pretty human table (default)
  evolution_report.py json       machine-readable ranking
  evolution_report.py candidate  print just the single top candidate's name
"""

import json
import math
import os
import sys

STATE_DIR = os.path.expanduser("~/.claude/self-improve")
SKILLS_DIR = os.path.expanduser("~/.claude/skills")
USAGE_PATH = os.path.join(STATE_DIR, "skill_usage.json")
OUTCOMES_PATH = os.path.join(STATE_DIR, "skill_outcomes.json")


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _learned_skill_names():
    names = []
    try:
        for entry in sorted(os.listdir(SKILLS_DIR)):
            if entry.startswith("."):
                continue
            if os.path.isfile(os.path.join(SKILLS_DIR, entry, "SKILL.md")):
                names.append(entry)
    except Exception:
        pass
    return names


def build_ranking():
    usage = _load(USAGE_PATH)
    outcomes = _load(OUTCOMES_PATH)
    names = _learned_skill_names()
    # Also include skills that have outcome/usage records but whose dir vanished,
    # so stats aren't silently lost; mark them missing.
    for extra in set(list(outcomes.keys()) + list(usage.keys())):
        if extra == "_meta":
            continue
        if extra not in names:
            names.append(extra)

    scored = []
    pending = []  # used but no outcomes recorded yet
    for name in names:
        u = usage.get(name) if isinstance(usage.get(name), dict) else {}
        o = outcomes.get(name) if isinstance(outcomes.get(name), dict) else {}
        uses = int(u.get("use_count", 0) or 0)
        succ = int(o.get("success_count", 0) or 0)
        fail = int(o.get("failure_count", 0) or 0)
        total = succ + fail
        exists = os.path.isfile(os.path.join(SKILLS_DIR, name, "SKILL.md"))
        row = {
            "name": name,
            "uses": uses,
            "success": succ,
            "failure": fail,
            "outcomes": total,
            "failure_rate": round(fail / total, 3) if total else None,
            "optimized_at": o.get("optimized_at"),
            "exists": exists,
        }
        if total == 0:
            pending.append(row)
            continue
        smoothed_fr = (fail + 1) / (total + 2)  # Laplace add-1
        use_weight = math.log1p(uses + total)
        row["priority"] = round(use_weight * smoothed_fr, 4)
        scored.append(row)

    scored.sort(key=lambda r: r["priority"], reverse=True)
    pending.sort(key=lambda r: r["uses"], reverse=True)
    return scored, pending


def _fmt_table(scored, pending):
    lines = []
    lines.append("스킬 진화 상태 — 최적화 후보 랭킹")
    lines.append("=" * 60)
    if not scored:
        lines.append("아직 outcome이 기록된 학습 스킬이 없습니다.")
        lines.append("(스킬이 실제로 사용되고 Stop 훅이 돌면 성공/실패가 쌓입니다.)")
    else:
        lines.append("{:<26} {:>5} {:>5} {:>5} {:>7} {:>8}".format(
            "skill", "use", "ok", "fail", "fail%", "priority"))
        lines.append("-" * 60)
        for r in scored:
            fr = "-" if r["failure_rate"] is None else "{:.0%}".format(r["failure_rate"])
            flag = " *opt" if r["optimized_at"] else ""
            miss = " (missing)" if not r["exists"] else ""
            lines.append("{:<26} {:>5} {:>5} {:>5} {:>7} {:>8}{}{}".format(
                r["name"][:26], r["uses"], r["success"], r["failure"],
                fr, r["priority"], flag, miss))
        top = scored[0]
        lines.append("")
        lines.append("→ 1순위 최적화 후보: {}  (/optimize-skill {})".format(
            top["name"], top["name"]))
    if pending:
        lines.append("")
        lines.append("outcome 대기 중 (사용은 됐으나 성공/실패 미기록):")
        lines.append("  " + ", ".join(
            "{}({}회)".format(r["name"], r["uses"]) for r in pending[:12]))
    return "\n".join(lines)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "table"
    scored, pending = build_ranking()
    if mode == "json":
        print(json.dumps({"candidates": scored, "pending": pending},
                         ensure_ascii=False, indent=2))
    elif mode == "candidate":
        print(scored[0]["name"] if scored else "")
    else:
        print(_fmt_table(scored, pending))


if __name__ == "__main__":
    main()
