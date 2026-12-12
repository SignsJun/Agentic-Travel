"""Replay every accepted/rejected action, then independently call upstream scoring."""

import argparse
from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
import io
import json
from pathlib import Path

from travel_agent.environment import ChinaTravelEpisodeEnv
from travel_agent.rollout import write_json
from travel_agent.serialization import jsonable
from travel_agent.upstream import sandbox_fingerprint
from travel_agent.training import require_sandbox_trajectory
from agent_env.scripts.solve_script_with_harness import evaluate_one


def recorded_fields_match(actual, recorded):
    """Compare all recorded values while allowing additive observation fields."""
    if isinstance(recorded, dict):
        return (isinstance(actual, dict) and recorded.keys() <= actual.keys()
                and all(recorded_fields_match(actual[k], value) for k, value in recorded.items()))
    if isinstance(recorded, list):
        return (isinstance(actual, list) and len(actual) == len(recorded)
                and all(recorded_fields_match(a, r) for a, r in zip(actual, recorded, strict=True)))
    return actual == recorded


def verify(path):
    path = Path(path)
    trajectory = json.loads(path.read_text())
    require_sandbox_trajectory(trajectory)
    task = json.loads(path.with_name("task.private.json").read_text())
    plan = json.loads(path.with_name("plan.json").read_text())
    env = ChinaTravelEpisodeEnv(max_steps=max(60, len(trajectory["steps"]) + 1))
    try:
        env.reset(task, seed=trajectory["seed"])
        for step in trajectory["steps"]:
            result = env.step(step["action"])
            assert result.info["accepted"] == step["info"]["accepted"], (path, step["turn"], "accepted mismatch")
            recorded_result = step["observation"]["last_action_result"]
            actual_result = result.observation["last_action_result"]
            # New review fields are additive; every historically recorded value
            # is still checked, including nested fields and list contents.
            assert recorded_fields_match(actual_result, recorded_result), (path, step["turn"], "result mismatch")
            assert env.version == step["info"]["draft_version_after"], (path, step["turn"], "version mismatch")
        assert env.draft == plan, (path, "plan replay mismatch")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            official = evaluate_one("development_demo", task["uid"], deepcopy(task), deepcopy(plan), "zh")
        recorded = trajectory.get("evaluation") or {}
        for key in ("schema_pass", "commonsense_pass", "logical_pass", "all_pass"):
            assert official[key] == recorded.get(key), (path, key, "official evaluator mismatch")
        # Canonical input contains no hidden constraint/source keys.
        actor = json.dumps(trajectory["messages"], ensure_ascii=False)
        for key in ("hard_logic_py", "hard_logic_nl", "preference_py", "seed_plan_path"):
            assert key not in actor, (path, "private actor field", key)
        for code in task["hard_logic_py"]:
            assert code not in actor, (path, "oracle DSL leaked")
        result = {"task_id": task["uid"], "trajectory": str(path.resolve()),
                  "action_replay_pass": True, "actor_oracle_isolation_pass": True,
                  "sandbox_fingerprint": sandbox_fingerprint(),
                  "official_evaluation_matches": True, "official": jsonable(official)}
        write_json(path.with_name("verification.json"), result)
        return result
    finally:
        env.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("runs", nargs="+", help="Run directories or trajectory.json files")
    args = parser.parse_args()
    paths = []
    for raw in args.runs:
        path = Path(raw)
        paths.extend(sorted(path.rglob("trajectory.json")) if path.is_dir() else [path])
    if not paths:
        parser.error("No trajectories found")
    for path in paths:
        result = verify(path)
        print(json.dumps({"task_id": result["task_id"], "replay": True,
                          "official_all_pass": result["official"]["all_pass"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
