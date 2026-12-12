import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_horizon_report import coverage, embedded_json, public_run


def test_partial_plan_keeps_missing_days_in_the_denominator():
    plan = {"itinerary": [{"day": 1, "activities": [{"type": "attraction", "position": "A"}]}]}
    days = coverage(plan, 5)
    assert len(days) == 5 and sum(d["filled"] for d in days) == 1
    assert sum(d["three_meals"] for d in days) == 0
    assert all(d["attractions"] == 0 and not d["filled"] for d in days[1:])


def test_public_snapshot_omits_oracle_and_internal_message_fields():
    trace = {"task_public": {"uid": "x", "days": 3, "start_city": "A", "target_city": "B", "people_number": 2,
                            "nature_language": "public request", "hard_logic_py": ["ORACLE_CANARY"]},
             "hard_logic_py": ["ORACLE_CANARY"], "private_info": "ORACLE_CANARY",
             "messages": [{"role": "system", "content": "ORACLE_CANARY"}], "steps": [], "status": "context_budget_exhausted",
             "reward": -0.5, "usage": {}, "infrastructure_invalid": False, "environment_version": "test",
             "interaction_contract_sha256": "test", "model_config": {"model": "test", "temperature": 0}, "max_steps": 60}
    result = public_run(trace, {"itinerary": []})
    assert "ORACLE_CANARY" not in json.dumps(result)
    assert result["metrics"] is None and result["official_checks"]["all_pass"] is None


def test_embedded_task_text_cannot_close_the_data_script():
    original = {"query": '</script><img src=x onerror="alert(1)">'}
    encoded = embedded_json(original)
    assert "</script>" not in encoded and "<img" not in encoded
    assert json.loads(encoded) == original
