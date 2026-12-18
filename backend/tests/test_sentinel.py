from pathlib import Path

from app.engine import run_all_experiments
from app.qa_tools import answer_question, get_alerts, get_coverage


def test_experiment_reduction_and_categories(tmp_path: Path):
    db = tmp_path / "test_sentinel.db"
    summary = run_all_experiments(db_path=db)

    # SENTINEL (C) should produce fewer total alerts & VLM calls than stateless baseline (A)
    assert summary["C"]["total_alerts"] < summary["A"]["total_alerts"]
    assert summary["C"]["vlm_calls"] < summary["A"]["vlm_calls"]

    sec_alerts = get_alerts(mode="C", category="security", db_path=db)
    rule_ids = {a["rule_id"] for a in sec_alerts}
    assert "SEC_LOITER_AFTER_HOURS" in rule_ids
    assert "SEC_REPEAT_VEHICLE" in rule_ids

    op_alerts = get_alerts(mode="C", category="operational", db_path=db)
    data_alerts = get_alerts(mode="C", category="data_integrity", db_path=db)
    assert {a["rule_id"] for a in op_alerts} >= {"OP_LOW_BATTERY", "OP_HIGH_WIND"}
    assert {a["rule_id"] for a in data_alerts} == {"DATA_GPS_DRIFT_DOCKED"}


def test_coverage_states_at_f006(tmp_path: Path):
    db = tmp_path / "test_sentinel.db"
    run_all_experiments(db_path=db)

    cov = {c["zone_id"]: c["state"] for c in get_coverage(frame_id="F006", db_path=db)}
    assert cov["main_gate"] == "OBSERVED_CLEAR"
    assert cov["garage"] == "NOT_OBSERVED"
    assert cov["rear_perimeter"] == "NOT_OBSERVED"


def test_adversarial_motorcycle_query_flags_unobserved(tmp_path: Path):
    db = tmp_path / "test_sentinel.db"
    run_all_experiments(db_path=db)

    resp = answer_question("Was there a motorcycle near the garage?", db_path=db)
    assert resp["grounded"] is True
    assert "NOT_OBSERVED" in resp["answer"]
    assert "F006" in resp["evidence_frame_ids"]