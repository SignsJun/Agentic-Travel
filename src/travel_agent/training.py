"""Data boundaries for later SFT / online GRPO, without importing GPU runtimes."""

from copy import deepcopy
import json

IGNORE_INDEX = -100


def require_sandbox_trajectory(trajectory):
    if trajectory.get("backend", "sandbox") != "sandbox" or trajectory.get("training_eligible") is False:
        raise ValueError("Live observations must not enter sandbox training")


def supervised_trajectory(trajectory, tokenizer, *, max_length=32768):
    """Validate provenance before converting an accepted sandbox rollout to SFT."""
    require_sandbox_trajectory(trajectory)
    if trajectory.get("infrastructure_invalid") or not (trajectory.get("evaluation") or {}).get("all_pass"):
        raise ValueError("SFT export requires an accepted, infrastructure-valid sandbox trajectory")
    return supervised_example(trajectory["messages"], trajectory["tools"], tokenizer, max_length=max_length)


def supervised_example(messages, tools, tokenizer, *, max_length=32768):
    """Use the target model chat template; only assistant tokens receive labels.

    Refuse non-prefix-stable chat templates or overlong samples instead of
    silently truncating an action/observation pair. Tokenizers are injected.
    """
    normalized = deepcopy(messages)
    for message in normalized:
        for call in message.get("tool_calls") or []:
            arguments = call["function"]["arguments"]
            if isinstance(arguments, str):
                parsed = json.loads(arguments)
                if not isinstance(parsed, dict):
                    raise ValueError("Tool arguments must be a JSON object")
                call["function"]["arguments"] = parsed

    def render(items, generation=False):
        result = tokenizer.apply_chat_template(items, tools=tools, tokenize=True,
                                               add_generation_prompt=generation)
        return list(result)

    tokens = render(normalized)
    if len(tokens) > max_length:
        raise ValueError("SFT sample exceeds max_length; no action is truncated")
    labels = [IGNORE_INDEX] * len(tokens)
    for index, message in enumerate(normalized):
        if message["role"] != "assistant":
            continue
        before = render(normalized[:index], generation=True)
        through = render(normalized[:index + 1])
        if through != tokens[:len(through)]:
            raise ValueError("Chat template does not preserve message-prefix boundaries")
        shared = 0
        for left, right in zip(before, through):
            if left != right:
                break
            shared += 1
        labels[shared:len(through)] = tokens[shared:len(through)]
    if all(label == IGNORE_INDEX for label in labels):
        raise ValueError("No assistant tokens to train")
    return {"input_ids": tokens, "attention_mask": [1] * len(tokens), "labels": labels}


def grpo_group_record(trajectories):
    """Framework-neutral complete group; infra-invalid groups are not trainable."""
    if not trajectories:
        raise ValueError("A GRPO group must contain samples for exactly one task")
    for trajectory in trajectories:
        require_sandbox_trajectory(trajectory)
    if len({t["task_id"] for t in trajectories}) != 1:
        raise ValueError("A GRPO group must contain samples for exactly one task")
    rewards = [float(t["reward"]) for t in trajectories]
    invalid = any(t.get("infrastructure_invalid") for t in trajectories)
    varying = max(rewards) - min(rewards) > 1e-8
    return {"task_id": trajectories[0]["task_id"], "rewards": rewards,
            "infrastructure_valid": not invalid, "has_reward_variance": varying,
            "useful_for_grpo": not invalid and varying,
            "trajectories": [{"trajectory_id": t["trajectory_id"], "messages": t["messages"],
                              "reward": t["reward"]} for t in trajectories]}
