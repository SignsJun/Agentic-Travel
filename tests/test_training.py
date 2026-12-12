import json
import pytest

from travel_agent.training import supervised_example, supervised_trajectory, grpo_group_record, IGNORE_INDEX


class Template:
    def apply_chat_template(self, messages, *, tools, tokenize, add_generation_prompt):
        text = ""
        for message in messages:
            text += "<" + message["role"] + ">" + str(message.get("content", ""))
            if message.get("tool_calls"):
                text += json.dumps(message["tool_calls"], sort_keys=True)
            text += "</end>"
        if add_generation_prompt:
            text += "<assistant>"
        return list(text.encode())


def test_sft_masks_user_and_tool_but_trains_assistant():
    messages = [{"role": "system", "content": "policy"}, {"role": "user", "content": "request"},
                {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "query", "arguments": '{"x":1}'}}]},
                {"role": "tool", "content": "private-to-context-observation"}]
    result = supervised_example(messages, [], Template())
    decoded = bytes(token for token in result["labels"] if token != IGNORE_INDEX).decode()
    assert "query" in decoded and "request" not in decoded and "observation" not in decoded
    assert len(result["labels"]) == len(result["input_ids"])


def test_sft_does_not_truncate_tool_calls():
    with pytest.raises(ValueError, match="max_length"):
        supervised_example([{"role": "assistant", "content": "long action"}], [], Template(), max_length=3)


def test_grpo_does_not_learn_from_infrastructure_failures_or_constant_groups():
    base = {"task_id": "x", "trajectory_id": "1", "reward": 1.0, "messages": [], "infrastructure_invalid": False}
    assert not grpo_group_record([base, dict(base)])["useful_for_grpo"]
    assert grpo_group_record([base, {**base, "reward": 0.2}])["useful_for_grpo"]
    assert not grpo_group_record([base, {**base, "reward": 0.2, "infrastructure_invalid": True}])["useful_for_grpo"]


def test_live_trajectories_cannot_enter_sandbox_sft_or_grpo():
    live = {"backend": "live", "training_eligible": False}
    with pytest.raises(ValueError, match="Live"):
        grpo_group_record([live])
    with pytest.raises(ValueError, match="Live"):
        supervised_trajectory(live, Template())
