"""One observation/action contract for demo, teacher collection and RL groups."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import time
from uuid import uuid4

from travel_agent.client import ModelClient
from travel_agent.environment import ChinaTravelEpisodeEnv, ENVIRONMENT_VERSION, OBSERVATION_VERSION
from travel_agent.evaluation import REWARD_VERSION
from travel_agent.prompts import SYSTEM_PROMPT, PROMPT_VERSION
from travel_agent.serialization import dumps
from travel_agent.tasks import public_task, task_hash
from travel_agent.tools import TOOL_SCHEMAS, TOOL_SCHEMA_VERSION
from travel_agent.upstream import UPSTREAM_COMMIT, sandbox_fingerprint, repository_state

DEFAULT_MAX_INPUT_CHARS = 280_000


def write_json(path, value):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(dumps(value, pretty=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def run_one(task, output_dir, *, config=None, max_steps=60, seed=0, group_id=None,
            client_factory=ModelClient, env_factory=ChinaTravelEpisodeEnv, max_input_chars=DEFAULT_MAX_INPUT_CHARS):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    trace_path = output / "trajectory.json"
    if trace_path.exists():
        raise FileExistsError("Use a fresh directory; existing trajectories must not be overwritten")
    trajectory = {"trajectory_id": str(uuid4()), "task_id": task["uid"], "seed": seed,
                  "backend": "sandbox", "training_eligible": True,
                  "group_id": group_id, "task_hash": task_hash(task), "task_public": public_task(task),
                  "created_at": datetime.now(timezone.utc).isoformat(), "status": "running",
                  "environment_version": ENVIRONMENT_VERSION, "upstream_commit": UPSTREAM_COMMIT,
                  "sandbox_fingerprint": sandbox_fingerprint(),
                  "interaction_contract_sha256": hashlib.sha256(dumps({"system": SYSTEM_PROMPT, "tools": TOOL_SCHEMAS}).encode()).hexdigest(),
                  "observation_version": OBSERVATION_VERSION, "tool_schema_version": TOOL_SCHEMA_VERSION,
                  "reward_version": REWARD_VERSION, "prompt_version": PROMPT_VERSION, "tools": TOOL_SCHEMAS,
                  "messages": [], "steps": [], "reward": 0.0, "evaluation": None,
                  "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                  "infrastructure_invalid": False, "max_steps": max_steps,
                  "max_input_chars": max_input_chars, "git": repository_state()}
    env = env_factory(max_steps=max_steps)
    client = None
    started = time.monotonic()
    try:
        initial = env.reset(task, seed=seed)
        messages = [{"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": initial.model_text()}]
        trajectory["messages"] = messages
        client = client_factory(config)
        trajectory["model_config"] = asdict(client.config)
        write_json(output / "task.private.json", task)
        write_json(trace_path, trajectory)
        for turn in range(1, max_steps + 1):
            if sum(len(dumps(m)) for m in messages) > max_input_chars:
                final = env.abort("context_budget_exhausted")
                trajectory.update(status="context_budget_exhausted", reward=final.reward)
                break
            call_started = time.monotonic()
            assistant, api_meta = client.complete(messages, TOOL_SCHEMAS)
            model_seconds = round(time.monotonic() - call_started, 3)
            for key in trajectory["usage"]:
                trajectory["usage"][key] += int(api_meta.get("usage", {}).get(key, 0))
            messages.append(assistant)
            calls = assistant.get("tool_calls") or []
            if not calls:
                final = env.abort("assistant_finished_without_submit")
                trajectory.update(status="assistant_finished_without_submit", reward=final.reward)
                break
            if len(calls) != 1:
                action = {"name": "parallel_tool_calls_rejected", "arguments": {}}
                result = env.step(action)
                for call in calls:
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": result.model_text()})
            else:
                call = calls[0]
                function = call.get("function") or {}
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                except json.JSONDecodeError:
                    arguments = None
                action = {"name": function.get("name"), "arguments": arguments}
                result = env.step(action)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result.model_text()})
            step = {"turn": turn, "action": action, "observation": deepcopy(result.observation),
                    "model_seconds": model_seconds, "api": api_meta,
                    "reward": result.reward, "terminated": result.terminated, "truncated": result.truncated,
                    "info": deepcopy(result.info), "observation_characters": len(result.model_text())}
            trajectory["steps"].append(step)
            with (output / "events.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(dumps(step) + "\n")
            write_json(output / "plan.json", env.draft)
            write_json(trace_path, trajectory)
            print(dumps({"task_id": task["uid"], "turn": turn, "tool": action["name"],
                         "accepted": result.info["accepted"], "draft_version": env.version,
                         "done": result.done}), flush=True)
            if result.done:
                trajectory.update(status=result.info.get("termination_reason", "done"),
                                  reward=result.reward, evaluation=deepcopy(result.info.get("evaluation")),
                                  infrastructure_invalid=result.info.get("infrastructure_invalid", False))
                break
        else:
            trajectory["status"] = "max_steps"
            trajectory["reward"] = -0.5
    except KeyboardInterrupt:
        trajectory.update(status="interrupted", infrastructure_invalid=True)
        raise
    except Exception as exc:
        secret = getattr(client, "api_key", None)
        error = f"{type(exc).__name__}: {exc}"
        if secret:
            error = error.replace(secret, "[REDACTED]")
        trajectory.update(status="infrastructure_error", infrastructure_invalid=True, error=error)
    finally:
        if env.task is not None:
            write_json(output / "plan.json", env.draft)
            trajectory["environment_events"] = deepcopy(env.events)
        env.close()
        if client is not None:
            client.close()
        trajectory["elapsed_seconds"] = round(time.monotonic() - started, 3)
        write_json(trace_path, trajectory)
        write_json(output / "evaluation.json", trajectory["evaluation"] or
                   {"status": trajectory["status"], "infrastructure_invalid": trajectory["infrastructure_invalid"]})
    return trajectory


def run_batch(tasks, output_dir, *, config=None, max_steps=60, workers=1, samples_per_task=1,
              client_factory=ModelClient):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"backend": "sandbox", "task_ids": [t["uid"] for t in tasks], "samples_per_task": samples_per_task,
                "workers": workers, "max_steps": max_steps, "upstream_commit": UPSTREAM_COMMIT,
                "prompt_version": PROMPT_VERSION, "max_input_chars": DEFAULT_MAX_INPUT_CHARS,
                "git": repository_state()}
    write_json(output / "manifest.json", manifest)
    finished = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = []
        for task in tasks:
            group = str(uuid4())
            for sample in range(samples_per_task):
                futures.append(pool.submit(run_one, task, output / f"{task['uid']}-s{sample}",
                                           config=config, max_steps=max_steps, seed=sample, group_id=group,
                                           client_factory=client_factory))
        for future in as_completed(futures):
            finished.append(future.result())
            write_json(output / "summary.json", summarize(finished, expected=len(tasks) * samples_per_task))
    finished.sort(key=lambda t: (t["task_id"], t["seed"]))
    with (output / "sft.accepted.jsonl").open("w", encoding="utf-8") as handle:
        for trajectory in finished:
            if trajectory.get("evaluation", {}) and trajectory["evaluation"].get("all_pass") and not trajectory["infrastructure_invalid"]:
                handle.write(dumps({"backend": "sandbox", "task_id": trajectory["task_id"], "trajectory_id": trajectory["trajectory_id"],
                                    "messages": trajectory["messages"], "tools": trajectory["tools"],
                                    "trainable_roles": ["assistant"], "reward_version": REWARD_VERSION}) + "\n")
    with (output / "rollouts.jsonl").open("w", encoding="utf-8") as handle:
        for trajectory in finished:
            handle.write(dumps({"backend": "sandbox", "task_id": trajectory["task_id"], "group_id": trajectory["group_id"],
                                "trajectory_id": trajectory["trajectory_id"], "messages": trajectory["messages"],
                                "reward": trajectory["reward"], "status": trajectory["status"],
                                "infrastructure_invalid": trajectory["infrastructure_invalid"]}) + "\n")
    summary = summarize(finished, expected=len(tasks) * samples_per_task)
    write_json(output / "summary.json", summary)
    return summary


def summarize(trajectories, expected=None):
    count = len(trajectories)
    denominator = expected or count
    results = [{"task_id": t["task_id"], "sample": t["seed"], "status": t["status"],
                "steps": len(t["steps"]), "reward": t["reward"],
                "all_pass": bool((t.get("evaluation") or {}).get("all_pass")),
                "schema_pass": bool((t.get("evaluation") or {}).get("schema_pass")),
                "commonsense_pass": bool((t.get("evaluation") or {}).get("commonsense_pass")),
                "logical_pass": bool((t.get("evaluation") or {}).get("logical_pass")),
                "elapsed_seconds": t["elapsed_seconds"], "usage": t["usage"],
                "infrastructure_invalid": t["infrastructure_invalid"]} for t in trajectories]
    groups = {}
    for t in trajectories:
        groups.setdefault(t.get("group_id") or t["trajectory_id"], []).append(t)
    return {"expected": denominator, "completed": count, "successes": sum(r["all_pass"] for r in results),
            "success_rate": sum(r["all_pass"] for r in results) / max(1, denominator),
            "mean_reward": sum(r["reward"] for r in results) / max(1, denominator),
            "infrastructure_invalid": sum(r["infrastructure_invalid"] for r in results),
            "usage": {key: sum(t["usage"][key] for t in trajectories) for key in ("prompt_tokens", "completion_tokens", "total_tokens")},
            "groups": [{"group_id": gid, "count": len(ts), "rewards": [t["reward"] for t in ts],
                        "has_reward_variance": len({t["reward"] for t in ts}) > 1,
                        "sampling_valid": not any(t["infrastructure_invalid"] for t in ts)} for gid, ts in groups.items()],
            "results": results}
