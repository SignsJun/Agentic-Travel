"""Score saved itineraries with the pinned ChinaTravel TPC evaluator.

No model calls and no policy/reward changes. Repeated task samples use unique
evaluation dictionary keys; their query annotations and plans remain unchanged.
"""

import argparse
from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
import io
import json
from pathlib import Path

from travel_agent.upstream import ROOT, UPSTREAM, UPSTREAM_COMMIT, sandbox_fingerprint
from travel_agent.rollout import write_json
from chinatravel.evaluation.schema_constraint import evaluate_schema_constraints
from chinatravel.evaluation.commonsense_constraint import evaluate_commonsense_constraints
from chinatravel.evaluation.hard_constraint import evaluate_hard_constraints_v2
from eval_tpc import cal_default_pr_score


def score(records):
    index = [record["run_id"] for record in records]
    queries = {r["run_id"]: deepcopy(r["task"]) for r in records}
    plans = {r["run_id"]: deepcopy(r["plan"]) for r in records}
    schema = json.loads((UPSTREAM / "chinatravel/evaluation/output_schema.json").read_text())
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        schema_rate, _, schema_ids = evaluate_schema_constraints(index, plans, schema)
        macro, micro, _, common_ids = evaluate_commonsense_constraints(index, queries, plans, lang="zh")
        _, _, conditional_micro, _, _, logic_ids = evaluate_hard_constraints_v2(
            index, queries, plans, env_pass_id=common_ids, lang="zh")
        passed = set(schema_ids) & set(common_ids) & set(logic_ids)
        preferences = cal_default_pr_score(index, queries, plans, list(passed))
    values = {"schema": float(schema_rate), "MicEPR": float(micro), "MacEPR": float(macro),
              "C-LPR": float(conditional_micro), "FPR": len(passed) / len(index) * 100,
              "DAV": float(preferences[0] * 100), "ATT": float(preferences[1] * 100),
              "DDR": float(preferences[2] * 100)}
    # Exact weights/expression used in pinned upstream eval_tpc.py.
    values["overall"] = (.1 * values["MicEPR"] + .1 * values["MacEPR"]
                         + .25 * values["C-LPR"] + .4 * values["FPR"]
                         + .05 * values["DAV"] + .05 * values["ATT"] + .05 * values["DDR"])
    return values


def read_record(path, scope):
    path = Path(path).resolve()
    trace = json.loads((path / "trajectory.json").read_text())
    from travel_agent.training import require_sandbox_trajectory
    require_sandbox_trajectory(trace)
    return {"run_id": str(path.relative_to(ROOT)), "scope": scope,
            "task": json.loads((path / "task.private.json").read_text()),
            "plan": json.loads((path / "plan.json").read_text()),
            "sample": trace["seed"], "custom_reward_v1": trace["reward"]}


def explain(plan):
    days = len(plan["itinerary"])
    activities = [activity for day in plan["itinerary"] for activity in day["activities"]]
    attractions = sum(a["type"] == "attraction" for a in activities)
    meals = sum(a["type"] in {"breakfast", "lunch", "dinner"} for a in activities)
    def minutes(text):
        hour, minute = map(int, text.split(":"))
        return hour * 60 + minute
    transfers = [a["transports"] for a in activities if a["transports"]]
    transfer_time = sum(sum(minutes(t["end_time"]) - minutes(t["start_time"]) for t in route) for route in transfers)
    return {"days": days, "attractions": attractions, "meals": meals,
            "attractions_per_day": attractions / days, "meals_per_day": meals / days,
            "innercity_transfer_count": len(transfers),
            "mean_innercity_transfer_minutes": transfer_time / len(transfers) if transfers else 0}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo-summary", default=str(ROOT / "artifacts/v1-report/summary.json"))
    parser.add_argument("--group", default=str(ROOT / "artifacts/v1-grpo-group"))
    parser.add_argument("--output", default=str(ROOT / "artifacts/v1-official-evaluation"))
    args = parser.parse_args()
    demo_manifest = json.loads(Path(args.demo_summary).read_text())
    demo = [read_record(r["artifact_dir"], "final_demo_including_retry") for r in demo_manifest["final_results"]]
    group = [read_record(p.parent, "same_task_group") for p in sorted(Path(args.group).glob("*/plan.json"))]
    rows = []
    for record in demo + group:
        metrics = score([record])
        facts = explain(record["plan"])
        if metrics["FPR"] == 100:
            expected_dav = min(1.0, facts["attractions_per_day"] / 4) * 100
            expected_att = max(0.0, min(1.0, (120 - facts["mean_innercity_transfer_minutes"]) / 105)) * 100 if facts["innercity_transfer_count"] else 0
            expected_ddr = min(1.0, facts["meals_per_day"] / 3) * 100
            for key, expected in [("DAV", expected_dav), ("ATT", expected_att), ("DDR", expected_ddr)]:
                assert abs(metrics[key] - expected) < 1e-8, (record["run_id"], key)
        task = record["task"]
        rows.append({"run_id": record["run_id"], "scope": record["scope"], "task_id": task["uid"],
                     "start_city": task["start_city"], "target_city": task["target_city"],
                     "sample": record["sample"], "custom_reward_v1": record["custom_reward_v1"],
                     "official_scores": metrics, "raw_facts": facts})
    result = {"upstream_commit": UPSTREAM_COMMIT, "evaluator": "vendor/ChinaTravel/eval_tpc.py",
              "sandbox_fingerprint": sandbox_fingerprint(),
              "scope": "Saved completed paths only; final demo includes explicit retry. Not a held-out benchmark.",
              "aggregates": {"final_demo_3": score(demo), "same_task_group_4": score(group),
                             "all_completed_paths_7": score(demo + group)}, "paths": rows}
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "scores.json", result)
    lines = ["# ChinaTravel 官方 TPC 评分复算", "", "评分日期：2026-10-19。使用项目固定的官方代码、原任务标注和保存行程重新计算，没有调用模型，也没有修改行程或训练 reward。", "",
             "## 三条最终开发行程", "", "| 行程 | Mic.EPR | Mac.EPR | C-LPR | FPR | DAV | ATT | DDR | Overall / 100 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for row in rows[:len(demo)]:
        m = row["official_scores"]
        lines.append(f"| {row['start_city']}→{row['target_city']} {row['raw_facts']['days']}天 | " + " | ".join(f"{m[k]:.2f}" for k in ["MicEPR", "MacEPR", "C-LPR", "FPR", "DAV", "ATT", "DDR", "overall"]) + " |")
    lines += ["", f"三条行程合并评分：**{result['aggregates']['final_demo_3']['overall']:.4f}/100**。采用最终已提交行程，深圳为显式重试后的结果；最初传输故障没有完整行程，不计入这个完成路径集合。", "",
              "## 同题四条路径", "", "| Sample | DAV | ATT | DDR | Overall / 100 | 自定义 reward v1 |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for row in rows[len(demo):]:
        m = row["official_scores"]
        lines.append(f"| {row['sample']} | {m['DAV']:.2f} | {m['ATT']:.2f} | {m['DDR']:.2f} | {m['overall']:.4f} | {row['custom_reward_v1']:.1f} |")
    lines += ["", f"四条路径合并评分：**{result['aggregates']['same_task_group_4']['overall']:.4f}/100**。", "",
              "## 官方分数解释", "", "```text", "Overall = 0.10 × Mic.EPR + 0.10 × Mac.EPR + 0.25 × C-LPR + 0.40 × FPR",
              "        + 0.05 × DAV + 0.05 × ATT + 0.05 × DDR", "```", "",
              "所有分项采用 0–100 刻度。当前 7 条路径 schema、环境常识、硬约束全部通过，基础部分均为 85 分；差异来自最后三个偏好分。", "",
              "- DAV：平均每天景点数除以 4，截到 [0,1] 再乘 100。", "- ATT：按每次非空市内接驳计算平均用时，使用 (120−分钟数)/105 归一化并截到 [0,1]。城际列车/航班本身时长不计入这个接驳平均值。", "- DDR：平均每天餐次除以 3，截到 [0,1] 再乘 100。", "",
              "三个偏好只有通过全部有效性门槛的行程才能取得非零分。", "",
              "## 每条行程的原始数量", "", "| 路径 | 天数 | 景点数 | 餐次数 | 平均市内接驳分钟 |", "| --- | ---: | ---: | ---: | ---: |"]
    for row in rows:
        f = row["raw_facts"]
        lines.append(f"| {row['run_id']} | {f['days']} | {f['attractions']} | {f['meals']} | {f['mean_innercity_transfer_minutes']:.4f} |")
    lines += ["", "## 对之前结论的修正", "",
              "此前四条路径均为 reward=1，准确地说是当前自定义 reward 只使用通过率和完整成功标志，未包含 DAV/ATT/DDR，因此产生饱和。官方 Overall 已能区分它们，不能把缺少组内奖励差异完全归因于题目过于简单。", "",
              "本次仅复算并报告官方分数，未改变 travel-terminal-v1。若后续采用官方偏好构造训练奖励，应另设 reward 版本并保持有效性门槛，同时检查是否过度鼓励堆景点/餐次。", "",
              "源码依据：[eval_tpc.py](../../vendor/ChinaTravel/eval_tpc.py)、[官方指标说明](../../vendor/ChinaTravel/TPC@AIC2025/readme.md)。", "",
              "机器可读结果：[scores.json](scores.json)。"]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"report": str((out / "report.md").resolve()), "aggregates": result["aggregates"],
                      "per_path_overall": [{"run_id": r["run_id"], "overall": r["official_scores"]["overall"]} for r in rows]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
