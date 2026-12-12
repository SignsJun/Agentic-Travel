import json

from travel_agent.client import ModelConfig
from travel_agent.rollout import run_batch
from travel_agent.tasks import load_tasks
from travel_agent.upstream import ROOT


class ScriptedClient:
    """Exercise the full rollout/export path without billing an API in tests."""
    def __init__(self, config=None):
        self.config = config or ModelConfig(model="test-policy")
        self.index = 0
        self.actions = [
            ("attractions_select", {"city": "杭州", "key": "name", "op": "eq", "value": "灵隐寺"}),
            ("upsert_day", {"day": 1, "activities": [{"type": "attraction", "entity_ref": "e0001", "start_time": "10:00", "end_time": "11:00"}]}),
            ("submit_plan", {"draft_version": 1}),
        ]

    def complete(self, messages, tools):
        name, args = self.actions[self.index]
        self.index += 1
        return {"role": "assistant", "content": None, "tool_calls": [{"id": f"call{self.index}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}]}, {"usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}

    def close(self):
        pass


def test_complete_rollout_exports_public_messages_private_metrics_and_fingerprints(tmp_path):
    task = load_tasks(ROOT / "data/demo/tasks.jsonl")[0]
    summary = run_batch([task], tmp_path, max_steps=10, client_factory=ScriptedClient)
    assert summary["completed"] == 1 and summary["infrastructure_invalid"] == 0
    row = json.loads((tmp_path / "rollouts.jsonl").read_text())
    assert row["status"] == "submitted"
    assert not summary["results"][0]["all_pass"]  # The scripted policy omitted the round trip.
    path = next(tmp_path.glob("*/trajectory.json"))
    trace = json.loads(path.read_text())
    assert len(trace["sandbox_fingerprint"]) == 64
    assert len(trace["interaction_contract_sha256"]) == 64
    assert len(trace["steps"]) == 3
    assert "hard_logic_py" not in json.dumps(trace["messages"])
    assert trace["evaluation"] and "evaluation" not in trace["steps"][-1]["observation"]
    assert (tmp_path / "sft.accepted.jsonl").read_text() == ""
