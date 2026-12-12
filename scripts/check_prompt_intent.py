"""Probe the actor's first-response intent summary; not a runtime classifier."""

import argparse
import json
from pathlib import Path
import re

from travel_agent.client import ModelClient
from travel_agent.environment import ChinaTravelEpisodeEnv
from travel_agent.prompts import SYSTEM_PROMPT, PROMPT_VERSION
from travel_agent.rollout import write_json
from travel_agent.tasks import load_tasks
from travel_agent.tools import TOOL_SCHEMAS
from travel_agent.upstream import ROOT


def extract_intent(content):
    match = re.search(r"意图\s*[:：]\s*(?:```(?:json)?\s*)?", content or "")
    if not match:
        return None
    try:
        return json.JSONDecoder().raw_decode(content[match.end():].lstrip())[0]
    except (ValueError, TypeError):
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(ROOT / "artifacts/prompt-v2.1/intent-probes.json"))
    args = parser.parse_args()
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    cases = json.loads((ROOT / "data/intent/cases.json").read_text())
    base = load_tasks(ROOT / "data/demo/tasks.jsonl")[2]
    rows = []
    client = ModelClient()
    try:
        for case in cases:
            task = {**base, "uid": "intent-probe-" + case["id"], "nature_language": case["query"]}
            env = ChinaTravelEpisodeEnv()
            try:
                initial = env.reset(task)
                message, meta = client.complete([
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": initial.model_text()}], TOOL_SCHEMAS)
            finally:
                env.close()
            intent = extract_intent(message.get("content"))
            expected = case["expected"]
            evidence_ok = bool(intent is not None and isinstance(intent.get("evidence"), list)
                               and all(isinstance(q, str) and q and q in case["query"] for q in intent["evidence"]))
            requires_evidence = expected["pace"] != "unspecified" or expected["sightseeing"] != "unspecified" or bool(expected["transport"])
            if requires_evidence:
                evidence_ok = evidence_ok and bool(intent.get("evidence"))
            passed = bool(intent and intent.get("pace") == expected["pace"]
                          and intent.get("sightseeing") == expected["sightseeing"]
                          and set(intent.get("transport", [])) == set(expected["transport"]) and evidence_ok)
            rows.append({**case, "intent": intent, "passed": passed, "evidence_is_user_quote": evidence_ok,
                         "single_tool_call": len(message.get("tool_calls") or []) == 1,
                         "assistant": message, "api": meta})
            write_json(args.output, {"purpose": "first-response semantic probes, not complete travel rollouts",
                       "prompt_version": PROMPT_VERSION, "count": len(cases), "completed": len(rows),
                       "passed": sum(row["passed"] for row in rows), "cases": rows})
            print(json.dumps({"id": case["id"], "passed": passed, "intent": intent}, ensure_ascii=False), flush=True)
    finally:
        client.close()


if __name__ == "__main__":
    main()
