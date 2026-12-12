"""Keep executable oracle constraints outside the actor's input."""

from copy import deepcopy
from pathlib import Path
import ast
import csv
import hashlib
import json

PUBLIC_FIELDS = {"uid", "start_city", "target_city", "days", "people_number", "nature_language"}


def public_task(task):
    return deepcopy({key: value for key, value in task.items() if key in PUBLIC_FIELDS})


def parse_csv_task(row):
    task = dict(row)
    for name in ("days", "people_number"):
        if task.get(name) not in (None, ""):
            task[name] = int(task[name])
    code = task.get("hard_logic_py")
    if isinstance(code, str):
        try:
            code = json.loads(code)
        except json.JSONDecodeError:
            code = ast.literal_eval(code)
    if not isinstance(code, list) or not all(isinstance(x, str) for x in code):
        raise ValueError("Task must contain a list of executable hard_logic_py constraints")
    # Official CSV cells encode DSL line breaks as literal backslash-n sequences.
    task["hard_logic_py"] = [x.replace("\\n", "\n") for x in code]
    return task


def load_tasks(path):
    path = Path(path)
    if path.suffix == ".csv":
        with path.open(encoding="utf-8", newline="") as handle:
            tasks = [parse_csv_task(row) for row in csv.DictReader(handle)]
    else:
        tasks = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    ids = [str(t["uid"]) for t in tasks]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate task IDs")
    for task in tasks:
        if not isinstance(task.get("hard_logic_py"), list) or not task["hard_logic_py"]:
            raise ValueError(f"Task {task.get('uid')} has no executable oracle annotations")
    return tasks


def task_hash(task):
    return hashlib.sha256(json.dumps(task, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
