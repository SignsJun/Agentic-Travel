"""The official evaluator is authoritative; private DSL never enters observations."""

from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
import io
import json
from threading import RLock

from travel_agent.upstream import UPSTREAM
from travel_agent.serialization import jsonable

EVALUATOR_LOCK = RLock()  # Upstream evaluators use process-level language globals.
REWARD_VERSION = "travel-terminal-v1"


def schema_errors(plan):
    from jsonschema import Draft7Validator
    schema = json.loads((UPSTREAM / "chinatravel/evaluation/output_schema.json").read_text())
    return [{"path": list(e.absolute_path), "message": e.message}
            for e in Draft7Validator(schema).iter_errors(plan)]


def public_checks(task_public, plan, lang="zh"):
    with EVALUATOR_LOCK, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        from chinatravel.symbol_verification import commonsense_constraint as common
        common._set_tool_lang(lang)
        issues = []
        checks = {}
        for name in ("Is_activity_grounded", "Is_intercity_transport_correct", "Is_attractions_correct",
                     "Is_hotels_correct", "Is_restaurants_correct", "Is_transport_correct", "Is_time_correct", "Is_space_correct"):
            try:
                table, errors = getattr(common, name)(task_public, deepcopy(plan), verbose=False)
                flags = {str(k): int(v) for k, v in table.iloc[0].items()}
                checks.update(flags)
                if any(flags.values()):
                    issues.append({"check": name, "errors": jsonable(errors)})
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                issues.append({"check": name, "errors": ["草稿未完整，无法检查：" + str(exc)]})
                checks[name] = 1
        return {"schema_errors": schema_errors(plan), "commonsense_pass": not any(checks.values()),
                "checks": checks, "issues": issues}


def evaluate_terminal(task, plan, lang="zh"):
    with EVALUATOR_LOCK, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        from chinatravel.evaluation.schema_constraint import evaluate_schema_constraints
        from chinatravel.evaluation.commonsense_constraint import evaluate_commonsense_constraints
        from chinatravel.evaluation.hard_constraint import evaluate_hard_constraints_v2
        uid = str(task["uid"])
        schema = json.loads((UPSTREAM / "chinatravel/evaluation/output_schema.json").read_text())
        _, schema_table, schema_ids = evaluate_schema_constraints([uid], {uid: plan}, schema)
        _, _, common_table, common_ids = evaluate_commonsense_constraints([uid], {uid: task}, {uid: deepcopy(plan)}, lang=lang)
        _, _, _, _, logic_table, logic_ids = evaluate_hard_constraints_v2(
            [uid], {uid: task}, {uid: deepcopy(plan)}, env_pass_id=common_ids, lang=lang)
        common = {k: int(v) for k, v in common_table.iloc[0].items() if k != "data_id"}
        logic = {k: int(v) for k, v in logic_table.iloc[0].items() if k != "data_id"}
        schema_pass, common_pass, logic_pass = uid in schema_ids, uid in common_ids, uid in logic_ids
        all_pass = schema_pass and common_pass and logic_pass
        common_fraction = sum(v == 0 for v in common.values()) / max(1, len(common))
        logic_fraction = sum(logic.values()) / max(1, len(logic))
        grounded = common.get("Invalid or ungrounded activity entity", 1) == 0
        nonempty = bool(plan.get("itinerary")) and all(day.get("activities") for day in plan["itinerary"])
        # Partial constraint credit is gated by structure, non-empty itinerary and DB grounding.
        reward = (0.2 * common_fraction + 0.3 * logic_fraction + 0.5 * int(all_pass)
                  if schema_pass and grounded and nonempty else -0.5)
        return {"reward_version": REWARD_VERSION, "reward": round(reward, 6), "reward_valid": True,
                "schema_pass": schema_pass, "commonsense_pass": common_pass,
                "logical_pass": logic_pass, "all_pass": all_pass,
                "commonsense_fraction": common_fraction, "logical_fraction": logic_fraction,
                "commonsense_details": common, "logical_details": logic,
                "schema_details": jsonable(schema_table.to_dict("records"))}
