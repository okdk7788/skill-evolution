"""Tests for the skill-evolution plugin: outcome store, Stop-hook attribution,
and the optimization-candidate ranking. Run with:  python3 -m pytest -q
"""

import importlib
import os
import sys

import pytest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    """Fresh outcome_store bound to a temp state dir."""
    import outcome_store
    importlib.reload(outcome_store)
    monkeypatch.setattr(outcome_store, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(outcome_store, "STORE_PATH", str(tmp_path / "skill_outcomes.json"))
    monkeypatch.setattr(outcome_store, "LOCK_PATH", str(tmp_path / "skill_outcomes.lock"))
    return outcome_store


# ---- outcome_store ---------------------------------------------------------

def test_apply_events_counts_and_seeds(store):
    store.apply_events([("alpha", "success"), ("alpha", "failure"), ("beta", "success")],
                       session_id="s1", new_offset=10)
    recs = store.all_records()
    assert recs["alpha"]["success_count"] == 1
    assert recs["alpha"]["failure_count"] == 1
    assert recs["alpha"]["last_outcome"] == "failure"
    assert recs["beta"]["success_count"] == 1
    assert store.get_offset("s1") == 10


def test_apply_events_ignores_bad_kind(store):
    store.apply_events([("alpha", "meh"), ("", "success")], session_id="s1", new_offset=1)
    assert store.all_records() == {}


def test_offset_dedupe_roundtrip(store):
    store.apply_events([("alpha", "success")], session_id="s2", new_offset=5)
    assert store.get_offset("s2") == 5
    assert store.get_offset("unknown") == 0


def test_mark_optimized_snapshots(store):
    store.apply_events([("alpha", "failure"), ("alpha", "failure"), ("alpha", "success")],
                       session_id="s1", new_offset=3)
    store.mark_optimized("alpha")
    rec = store.all_records()["alpha"]
    assert rec["optimized_at"] is not None
    assert rec["optimized_from"] == {"success": 1, "failure": 2}


# ---- capture_outcome.compute_outcomes (pure attribution) -------------------

def _assistant_skill(name):
    return {"type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": "Skill",
                                     "input": {"skill": name}}]}}


def _assistant_other():
    return {"type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": "Bash",
                                     "input": {"command": "ls"}}]}}


def _tool_error():
    return {"type": "user",
            "message": {"content": [{"type": "tool_result", "is_error": True,
                                     "content": "boom"}]}}


def _tool_ok():
    return {"type": "user",
            "message": {"content": [{"type": "tool_result", "content": "fine"}]}}


def _user_text(text):
    return {"type": "user", "message": {"content": text}}


def test_success_when_no_failure_signal():
    import capture_outcome
    rows = [_assistant_skill("alpha"), _tool_ok(), _assistant_other()]
    assert capture_outcome.compute_outcomes(rows, {"alpha"}) == {"alpha": "success"}


def test_failure_on_tool_error_after_use():
    import capture_outcome
    rows = [_assistant_skill("alpha"), _assistant_other(), _tool_error()]
    assert capture_outcome.compute_outcomes(rows, {"alpha"}) == {"alpha": "failure"}


def test_failure_on_user_correction_ko():
    import capture_outcome
    rows = [_assistant_skill("alpha"), _user_text("아니 그게 아니라 다시 해줘")]
    assert capture_outcome.compute_outcomes(rows, {"alpha"}) == {"alpha": "failure"}


def test_failure_on_user_correction_en():
    import capture_outcome
    rows = [_assistant_skill("alpha"), _user_text("no, that's wrong")]
    assert capture_outcome.compute_outcomes(rows, {"alpha"}) == {"alpha": "failure"}


def test_error_before_use_does_not_count():
    import capture_outcome
    # error happens BEFORE the skill is used -> not attributed as failure
    rows = [_tool_error(), _assistant_skill("alpha"), _tool_ok()]
    assert capture_outcome.compute_outcomes(rows, {"alpha"}) == {"alpha": "success"}


def test_unlearned_skill_ignored():
    import capture_outcome
    rows = [_assistant_skill("ghost"), _tool_error()]
    assert capture_outcome.compute_outcomes(rows, {"alpha"}) == {}


def test_namespace_prefix_stripped():
    import capture_outcome
    rows = [_assistant_skill("plugin:alpha"), _tool_ok()]
    assert capture_outcome.compute_outcomes(rows, {"alpha"}) == {"alpha": "success"}


def test_tool_result_row_not_treated_as_correction():
    import capture_outcome
    # a tool_result user row containing the word "wrong" must NOT be read as a
    # human correction
    rows = [_assistant_skill("alpha"),
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "content": "the wrong file was deleted"}]}}]
    assert capture_outcome.compute_outcomes(rows, {"alpha"}) == {"alpha": "success"}


def test_multiple_skills_share_segment_verdict():
    import capture_outcome
    rows = [_assistant_skill("alpha"), _assistant_skill("beta"), _tool_error()]
    out = capture_outcome.compute_outcomes(rows, {"alpha", "beta"})
    assert out == {"alpha": "failure", "beta": "failure"}


# ---- evolution_report ranking ---------------------------------------------

def test_ranking_prioritizes_used_and_failing(tmp_path, monkeypatch):
    import evolution_report
    importlib.reload(evolution_report)
    # skills dir with two learned skills
    skills = tmp_path / "skills"
    for n in ("hot", "cold"):
        d = skills / n
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text("---\nname: %s\ndescription: x\n---\nbody\n" % n)
    monkeypatch.setattr(evolution_report, "SKILLS_DIR", str(skills))

    usage = tmp_path / "skill_usage.json"
    outcomes = tmp_path / "skill_outcomes.json"
    usage.write_text('{"hot": {"use_count": 40}, "cold": {"use_count": 3}}')
    outcomes.write_text('{"hot": {"success_count": 10, "failure_count": 30},'
                        ' "cold": {"success_count": 3, "failure_count": 0}}')
    monkeypatch.setattr(evolution_report, "USAGE_PATH", str(usage))
    monkeypatch.setattr(evolution_report, "OUTCOMES_PATH", str(outcomes))

    scored, pending = evolution_report.build_ranking()
    assert scored[0]["name"] == "hot"
    assert scored[0]["failure_rate"] == 0.75
    assert pending == []


def test_ranking_pending_when_no_outcomes(tmp_path, monkeypatch):
    import evolution_report
    importlib.reload(evolution_report)
    skills = tmp_path / "skills"
    d = skills / "fresh"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: fresh\ndescription: x\n---\nbody\n")
    monkeypatch.setattr(evolution_report, "SKILLS_DIR", str(skills))
    usage = tmp_path / "u.json"
    outc = tmp_path / "o.json"
    usage.write_text('{"fresh": {"use_count": 2}}')
    outc.write_text("{}")
    monkeypatch.setattr(evolution_report, "USAGE_PATH", str(usage))
    monkeypatch.setattr(evolution_report, "OUTCOMES_PATH", str(outc))
    scored, pending = evolution_report.build_ranking()
    assert scored == []
    assert pending[0]["name"] == "fresh"
