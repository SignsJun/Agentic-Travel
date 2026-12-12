"""Analyze the prompt experiment; adds no runtime intent/scoring stages."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_prompt_intent import extract_intent
from score_saved_plans import score, read_record, explain
from travel_agent.rollout import write_json
from travel_agent.upstream import ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", default=str(ROOT / "artifacts/prompt-v2.1/rollouts"))
    parser.add_argument("--output", default=str(ROOT / "artifacts/prompt-v2.1/comparison"))
    args = parser.parse_args()
    old = json.loads((ROOT / "artifacts/v1-official-evaluation/scores.json").read_text())
    old_rows = {row["task_id"]: row for row in old["paths"] if row["scope"] == "final_demo_including_retry"}
    rows = []
    for path in sorted(Path(args.runs).glob("*/trajectory.json")):
        trace = json.loads(path.read_text())
        record = read_record(path.parent, "prompt_v2_experiment")
        plan = record["plan"]
        first = next((m for m in trace["messages"] if m["role"] == "assistant"), {})
        intent = extract_intent(first.get("content"))
        coverage = []
        meal_time_notes = []
        for day in plan["itinerary"]:
            counts = {kind: sum(a["type"] == kind for a in day["activities"]) for kind in ("breakfast", "lunch", "dinner")}
            coverage.append({"day": day["day"], "counts": counts, "complete": all(c == 1 for c in counts.values()),
                             "attractions": sum(a["type"] == "attraction" for a in day["activities"])})
            for activity in day["activities"]:
                window = {"breakfast": ("06:00", "09:00"), "lunch": ("11:00", "14:00"),
                          "dinner": ("17:00", "20:00")}.get(activity["type"])
                if window and not (window[0] <= activity["start_time"] < activity["end_time"] <= window[1]):
                    meal_time_notes.append({"day": day["day"], "type": activity["type"],
                                            "time": activity["start_time"] + "-" + activity["end_time"],
                                            "note": "outside the meal window requested by the prompt"})
        metrics = score([record]) if trace["status"] == "submitted" else None
        rows.append({"task_id": trace["task_id"], "query": record["task"]["nature_language"],
                     "target_city": record["task"]["target_city"], "days": record["task"]["days"],
                     "status": trace["status"], "steps": len(trace["steps"]), "intent": intent,
                     "rejected_actions": sum(not s["info"]["accepted"] for s in trace["steps"]),
                     "elapsed_seconds": trace.get("elapsed_seconds"), "usage": trace.get("usage"),
                     "prompt_version": trace.get("prompt_version"),
                     "intent_evidence_is_user_quote": bool(intent is not None and all(q in record["task"]["nature_language"] for q in intent.get("evidence", []))),
                     "official_scores": metrics, "facts": explain(plan) if plan["itinerary"] else None,
                     "meal_coverage": coverage, "all_days_have_three_meal_types": len(coverage) == record["task"]["days"] and all(x["complete"] for x in coverage),
                     "meal_time_notes": meal_time_notes,
                     "lodging_blocks": [{"day": d["day"], "position": a["position"], "start_time": a["start_time"], "end_time": a["end_time"]}
                                        for d in plan["itinerary"] for a in d["activities"] if a["type"] == "accommodation"],
                     "before": old_rows.get(trace["task_id"]), "artifact_dir": str(path.parent.resolve())})
    probes = json.loads((Path(args.runs).parent / "intent-probes.json").read_text())
    result = {"scope": "Small development experiment; old traces are historical, not a repeated randomized benchmark",
              "runtime_changes": ["Prompt v2.1", "public arithmetic meal_coverage in existing observation",
                                  "no-route errors identify the failed leg"],
              "new_runtime_tools": 0, "new_model_call_stages": 0,
              "intent_probes": {"passed": probes["passed"], "count": probes["count"]},
              "paths": rows}
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "results.json", result)
    lines = ["# Prompt v2.1：三餐完整与旅行意图实验", "", "日期：2026-10-19。没有新增工具、意图 Agent、模型调用阶段或奖励规则；修改 Prompt，在现有 observation 中增加缺餐计数，并让无路线错误指出具体路段。", "",
             "## 原三题与历史结果对照", "", "| 任务 | 旧餐次分 DDR | 新餐次分 DDR | 新逐天餐次 | 旧总分 | 新总分 | 新景点数 |", "| --- | ---: | ---: | --- | ---: | ---: | ---: |"]
    for row in rows:
        if not row["before"]:
            continue
        before = row["before"]["official_scores"]
        after = row["official_scores"] or {}
        meals = "; ".join(f"D{x['day']}:" + "/".join(str(v) for v in x["counts"].values()) for x in row["meal_coverage"])
        lines.append(f"| {row['target_city']} {row['days']}天 | {before['DDR']:.2f} | {after.get('DDR', 0):.2f} | {meals} | {before['overall']:.2f} | {after.get('overall', 0):.2f} | {(row['facts'] or {}).get('attractions', 0)} |")
    lines += ["", "逐天餐次顺序为早餐/午餐/晚餐；要求分别为 1，而非只检查总数达到 3。旧结果来自历史运行，远程模型生成未固定 RNG，分数变化不能仅归因于 Prompt。", "",
              "## 本轮官方评分明细", "", "| 任务 | FPR | DAV 景点 | ATT 交通 | DDR 餐次 | 总分 / 100 | 轮数 / 被拒动作 |", "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for row in rows:
        metrics = row["official_scores"] or {}
        label = row["target_city"] + " " + str(row["days"]) + "天"
        if row["task_id"].endswith("relaxed"):
            label += "（轻松）"
        elif row["task_id"].endswith("packed"):
            label += "（多逛）"
        lines.append(f"| {label} | " + " | ".join(f"{metrics.get(k, 0):.2f}" for k in ("FPR", "DAV", "ATT", "DDR", "overall")) + f" | {row['steps']} / {row['rejected_actions']} |")
    lines += ["", "官方有效性与用户偏好分开报告。被拒动作也计入轮数，不隐藏工具格式错误或失败重试；没有新增意图识别调用，不等于模型每次都能遵守单动作约定。", "",
              "## 同一道两天题的意图对照", "", "| 用户偏好 | 首轮识别 | 每天景点数 | 每天餐次 | DDR | 官方总分 |", "| --- | --- | --- | --- | ---: | ---: |"]
    for row in rows:
        if row["before"]:
            continue
        intent = row["intent"] or {}
        metrics = row["official_scores"] or {}
        label = "轻松慢游、少而精、少走路" if row["task_id"].endswith("relaxed") else "多逛、可紧凑、优先省时"
        attractions = "/".join(str(x["attractions"]) for x in row["meal_coverage"])
        meals = "/".join(str(sum(x["counts"].values())) for x in row["meal_coverage"])
        lines.append(f"| {label} | {intent.get('pace')}/{intent.get('sightseeing')}/{','.join(intent.get('transport', []))} | {attractions} | {meals} | {metrics.get('DDR', 0):.2f} | {metrics.get('overall', 0):.2f} |")
    lines += ["", "官方 DAV 倾向于更多景点，ATT 倾向于更短接驳。轻松游的较低 DAV 不自动等于没有满足用户；官方分数与用户偏好分别报告。原始硬约束未改，这两条人为追加偏好用于行为对照，不是新的官方标注。", "",
              "## 餐次分之外的时间核对", "",
              "逐天三餐计数之外，额外对照 Prompt 的早餐 06:00–09:00、午餐 11:00–14:00、晚餐 17:00–20:00 时段。这是报告侧检查，不修改官方评分或运行时规则。官方餐馆早餐分支没有酒店早餐同样的时段检查，因此 DDR/FPR 满分仍可能包含较晚早餐。", ""]
    for row in rows:
        for note in row["meal_time_notes"]:
            lines.append(f"- {row['task_id']}，第 {note['day']} 天 {note['type']}：{note['time']}，超出 Prompt 建议时段。")
    if not any(row["meal_time_notes"] for row in rows):
        lines.append("本轮各餐均位于上述时段内。")
    lines += ["",
              "## 意图识别探针", "", f"本轮 {probes['passed']}/{probes['count']} 个首轮探针与人工预期一致，且引用的 evidence 均来自用户原话。覆盖否定句、未指定、亲子不推断、只提必去景点、餐饮偏好、多逛但不赶、交通省钱/省时/步行等。", "",
              "这只是本轮样例结果，不是泛化准确率保证；探针只采样首轮摘要，没有执行完整行程。它复用正常 Actor 的 Prompt，不在运行时增加第二个识别模型。", "",
              "## 处理原则", "",
              "- 默认每天三餐各一次；观察草稿 missing/duplicates 后先补餐、修交通，再提交。",
              "- 用户明确不吃某餐或明确固定晚到/早返时，优先真实需求，说明例外，不伪造不可能的餐次。",
              "- 节奏、景点数量和交通偏好分开判断；没有说就保留 unspecified，而非冒充用户偏好。",
              "- 不为提高 DAV 强行凑四个景点，不为提高 ATT 默认一律打车。",
              "- 没有把三餐变成新的官方有效性硬门槛，也没有修改 reward v1。", "", "## 修订依据", "",
              "初版 v2 的五条行程均被官方判为有效，但其中轻松游为了酒店早餐插入了额外早晨住宿。原始记录保留在 artifacts/prompt-v2/rollouts。本轮 v2.1 明确首日早餐查餐馆、次日酒店早餐必须有前一晚住宿，重新运行全部五条，避免只凭 DDR 满分判断合理性。", "", "## 完整路径与依据", ""]
    for row in rows:
        lines += [f"### {row['task_id']}", "", row["query"], "", "```json", json.dumps(row["intent"], ensure_ascii=False, indent=2), "```", "",
                  f"状态：{row['status']}；动作轮数：{row['steps']}；三餐完整：{row['all_days_have_three_meal_types']}。", "",
                  f"[原始轨迹]({row['artifact_dir']}/trajectory.json) · [行程]({row['artifact_dir']}/plan.json) · [重放复评]({row['artifact_dir']}/verification.json)", ""]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(str(out / "report.md"))
    print(json.dumps({"intent_probes": result["intent_probes"],
                      "paths": [{"task_id": r["task_id"], "status": r["status"], "full_meals": r["all_days_have_three_meal_types"],
                                 "attractions": (r["facts"] or {}).get("attractions"), "scores": r["official_scores"], "intent": r["intent"]} for r in rows]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
