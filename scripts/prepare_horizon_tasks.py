"""Freeze three official human tasks without editing their requirements or DSL."""

import hashlib
from pathlib import Path

from travel_agent.rollout import write_json
from travel_agent.serialization import dumps
from travel_agent.tasks import load_tasks, public_task
from travel_agent.upstream import ROOT

SELECTED = {3: "h20241029143453343691", 4: "h20241029143759740039", 5: "h20241029143750930343"}
SOURCE_SHA256 = "2f0d61e37665a345bd428732ace6e1ce9d6de2af8d292047bcf5cc1c4f9cfc78"


def main():
    source = ROOT / "data/raw/human.csv"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != SOURCE_SHA256:
        raise ValueError("Official human.csv checksum changed")
    index = {task["uid"]: task for task in load_tasks(source)}
    selected = [index[uid] for uid in SELECTED.values()]
    for days, task in zip(SELECTED, selected, strict=True):
        assert (task["days"], task["start_city"], task["target_city"], task["people_number"]) == (days, "南京", "成都", 2)
    out = ROOT / "data/horizon"
    out.mkdir(parents=True, exist_ok=True)
    (out / "tasks.jsonl").write_text("".join(dumps(t) + "\n" for t in selected), encoding="utf-8")
    assert load_tasks(out / "tasks.jsonl") == selected
    write_json(out / "manifest.json", {
        "purpose": "3/4/5-day development stress trial, one preselected original task each; not a benchmark",
        "selection": "Same official human split, Nanjing to Chengdu, two people; themes and constraints differ",
        "source": "https://huggingface.co/datasets/LAMDA-NeSy/ChinaTravel/blob/main/human.csv",
        "source_sha256": digest, "dataset_license": "CC-BY-4.0",
        "normalization": "Official CSV parsing only; no natural-language or executable constraint edits",
        "tasks": [{"public": public_task(t), "constraint_count": len(t["hard_logic_py"])} for t in selected],
        "planned_protocol": {"samples_per_task": 1, "workers": 3, "max_steps": 60, "max_input_chars": 280000,
                             "model": "deepseek-flash", "temperature": 0.0, "prompt": "travel-prompt-v2.3-four-sights"}})
    print("Prepared 3 original human tasks (3/4/5 days), same route and group size.")


if __name__ == "__main__":
    main()
