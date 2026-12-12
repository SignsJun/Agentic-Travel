"""Build a public, portable dashboard; keep raw/oracle trajectories local."""

import argparse
from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from score_saved_plans import read_record, score
from report_map import itinerary_geography, load_basemap, load_city_pois
from travel_agent.rollout import write_json
from travel_agent.serialization import dumps
from travel_agent.tasks import public_task
from travel_agent.upstream import ROOT
from travel_agent.training import require_sandbox_trajectory


def coverage(plan, expected_days):
    result = []
    for number in range(1, expected_days + 1):
        acts = next((d["activities"] for d in plan["itinerary"] if d["day"] == number), [])
        meals = {kind: sum(a["type"] == kind for a in acts) for kind in ("breakfast", "lunch", "dinner")}
        sights = list(dict.fromkeys(a["position"] for a in acts if a["type"] == "attraction"))
        result.append({"day": number, "filled": bool(acts), "attractions": len(sights), "sights": sights,
                       "meals": meals, "three_meals": all(n == 1 for n in meals.values()),
                       "lodgings": sum(a["type"] == "accommodation" for a in acts)})
    return result


def public_run(trace, plan, metrics=None, verification=None):
    task = public_task(trace["task_public"])
    elapsed_chars = 0
    request_chars = []
    for message in trace["messages"]:
        if message["role"] == "assistant":
            request_chars.append(elapsed_chars)
        elapsed_chars += len(dumps(message))
    steps = []
    for step in trace["steps"]:
        obs = step["observation"]
        steps.append({"turn": step["turn"], "action": step["action"], "accepted": step["info"]["accepted"],
                      "model_seconds": step["model_seconds"], "usage": step.get("api", {}).get("usage", {}),
                      "feedback": obs["last_action_result"], "episode": obs["episode"],
                      "public_check": obs.get("public_check"),
                      "filled_days": obs["draft_summary"]["filled_days"]})
    notes = []
    for day in plan["itinerary"]:
        for activity in day["activities"]:
            window = {"breakfast": ("06:00", "09:00"), "lunch": ("11:00", "14:00"),
                      "dinner": ("17:00", "20:00")}.get(activity["type"])
            if window and not (window[0] <= activity["start_time"] < activity["end_time"] <= window[1]):
                notes.append(f"D{day['day']} {activity['type']} {activity['start_time']}–{activity['end_time']} 超出 Prompt 的完整建议时段。")
            if activity["type"] in {"train", "airplane"} and activity["end_time"] < activity["start_time"]:
                notes.append(f"D{day['day']} 城际交通 {activity['start_time']}→{activity['end_time']} 跨午夜；沙盒只给钟点，到达日期需另行确认。")
    daily = coverage(plan, int(task["days"]))
    lodging_count = sum(d["lodgings"] for d in daily)
    if lodging_count != int(task["days"]) - 1:
        notes.append(f"住宿条目 {lodging_count}，通常应为 {int(task['days']) - 1} 个过夜条目；部分计划可能未填完或重复记录。")
    checks = trace.get("evaluation") or {}
    return {"task": task, "status": trace["status"], "steps": steps, "plan": plan, "coverage": daily,
            "metrics": metrics, "official_checks": {k: checks.get(k) for k in ("schema_pass", "commonsense_pass", "logical_pass", "all_pass")},
            "reward": trace["reward"], "elapsed_seconds": trace.get("elapsed_seconds"), "usage": trace["usage"],
            "infrastructure_invalid": trace["infrastructure_invalid"], "git": trace.get("git"),
            "prompt_version": trace.get("prompt_version"), "environment_version": trace["environment_version"],
            "contract_sha256": trace["interaction_contract_sha256"],
            "model": trace["model_config"]["model"], "temperature": trace["model_config"]["temperature"],
            "max_steps": trace["max_steps"], "max_input_chars": trace.get("max_input_chars", 280000),
            "max_request_chars": max(request_chars, default=0), "archived_message_chars": elapsed_chars,
            "guard_rejections": sum(not s["accepted"] for s in steps), "notes": notes,
            "verified": bool(verification and all(verification.get(k) for k in
                ("action_replay_pass", "actor_oracle_isolation_pass", "official_evaluation_matches"))),
            "verification_available": bool(verification)}


def embedded_json(value):
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", nargs="+", default=["artifacts/horizon-2026-10-20/baseline"])
    parser.add_argument("--output", default="reports/long-horizon-2026-10-20")
    parser.add_argument("--map-data", default="artifacts/maps/chengdu.geojson", help="Cached OSM GeoJSON; no network calls during report generation")
    args = parser.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((ROOT / "data/horizon/manifest.json").read_text())
    archived = []
    city_pois = {}
    paths = [p for directory in args.runs for p in Path(directory).glob("*/trajectory.json")]
    paths.sort(key=lambda p: json.loads(p.read_text())["created_at"])
    for index, path in enumerate(paths):
        trace = json.loads(path.read_text())
        require_sandbox_trajectory(trace)
        plan = json.loads(path.with_name("plan.json").read_text())
        verification = json.loads(path.with_name("verification.json").read_text()) if path.with_name("verification.json").exists() else None
        metrics = score([read_record(path.parent, "horizon_baseline")]) if trace["status"] == "submitted" else None
        run = public_run(trace, plan, metrics, verification)
        city = run["task"]["target_city"]
        if city not in city_pois:
            city_pois[city] = load_city_pois(city)
        run["geography"] = itinerary_geography(plan, city, city_pois[city])
        run["source_directory"] = str(path.parent.resolve().relative_to(ROOT))
        folder = out / "downloads" / ("attempt-" + str(index + 1))
        folder.mkdir(parents=True, exist_ok=True)
        run["download_path"] = str(folder.relative_to(out))
        write_json(folder / "plan.json", plan)
        write_json(folder / "trace.public.json", run)
        archived.append(run)
    by_task = {}
    for run in archived:
        by_task.setdefault(run["task"]["uid"], []).append(run)
    runs = [attempts[-1] for attempts in by_task.values()]
    runs.sort(key=lambda r: r["task"]["days"])
    for run in runs:
        run["attempt_count"] = len(by_task[run["task"]["uid"]])
    expected = len(manifest["tasks"])
    total_days = sum(t["public"]["days"] for t in manifest["tasks"])
    summary = {"expected": expected, "archived": len(runs), "submitted": sum(r["status"] == "submitted" for r in runs),
               "official_pass": sum(r["official_checks"]["all_pass"] is True for r in runs),
               "expected_days": total_days, "filled_days": sum(d["filled"] for r in runs for d in r["coverage"]),
               "four_sight_days": sum(d["attractions"] >= 4 for r in runs for d in r["coverage"]),
               "three_meal_days": sum(d["three_meals"] for r in runs for d in r["coverage"]),
               "guard_rejections": sum(r["guard_rejections"] for r in runs), "attempt_count": len(archived),
               "infrastructure_failures": sum(r["infrastructure_invalid"] for r in archived),
               "initial_official_pass": sum(attempts[0]["official_checks"]["all_pass"] is True for attempts in by_task.values())}
    findings = json.loads((out / "findings.json").read_text()) if (out / "findings.json").exists() else {}
    data = {"generated_at": datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds"),
            "manifest": manifest, "summary": summary, "runs": runs,
            "basemap": load_basemap(args.map_data),
            "findings": findings,
            "attempts": [{k: r[k] for k in ("task", "status", "infrastructure_invalid", "elapsed_seconds", "git", "source_directory", "download_path")}
                         | {"steps": len(r["steps"])} for r in archived]}
    write_json(out / "summary.json", data)
    template = (ROOT / "scripts/templates/horizon-report.html").read_text()
    template = template.replace("__MAP_STYLES__", (ROOT / "scripts/templates/itinerary-map.css").read_text())
    template = template.replace("__MAP_SCRIPT__", (ROOT / "scripts/templates/itinerary-map.js").read_text())
    (out / "index.html").write_text(template.replace("__REPORT_DATA__", embedded_json(data)), encoding="utf-8")
    lines = ["# 3 / 4 / 5 天规划：现有 Harness 压力试跑", "", "2026-10-20。三条原始 human 任务，同为南京到成都、2 人，主题及约束不同；每题采样一次，不是留出 benchmark 或只改变天数的受控实验。", "",
             f"首轮官方通过 {summary['initial_official_pass']}/{expected}；最终官方完整通过 {summary['official_pass']}/{expected}；已提交 {summary['submitted']}/{expected}。共 {len(archived)} 次尝试，含 {summary['infrastructure_failures']} 次基础设施故障。失败和未完成保留在原分母。", "",
             "| 天数 | 状态 | 已填天数 | 逐天景点 | 三餐完整日 | 官方总分 | 步数 | Guard 拒绝 | 重放 |",
             "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | --- |"]
    for r in runs:
        metrics = r["metrics"]
        overall = f"{metrics['overall']:.2f}" if metrics else "未提交，不计总分"
        lines.append(f"| {r['task']['days']} | {r['status']} | {sum(d['filled'] for d in r['coverage'])} | {'/'.join(str(d['attractions']) for d in r['coverage'])} | {sum(d['three_meals'] for d in r['coverage'])} | {overall} | {len(r['steps'])} | {r['guard_rejections']} | {'通过' if r['verified'] else '无完整验证'} |")
    lines += ["", "- Prompt、模型、60 步和 280000 字符预算保持一致；未针对失败样本放宽预算或覆盖原记录。",
              "- 官方总分、训练 reward 和人工默认目标分别展示；未提交草稿的数量不代表已完成行程。",
              "- 景点按不同沙盒 POI 计数，尚无自动语义去重；三餐数量通过不代表完整时间窗、住宿及真实旅行体验最优。",
              "- HTML 与下载仅保存公开任务、行程、反馈及评分摘要；完整含私有标注的轨迹留在本地 artifacts。",
              "", "[网页概览](index.html) · [公开数据](summary.json)", "", "## 复评解读", ""]
    for notes in findings.get("by_task", {}).values():
        lines.extend("- " + note for note in notes)
    lines.extend("- " + note for note in findings.get("observations", []))
    lines += ["", "## 所有尝试", ""]
    for attempt in data["attempts"]:
        lines.append(f"- {attempt['task']['days']} 天：`{attempt['status']}`，{attempt['steps']} 轮，基础设施无效={attempt['infrastructure_invalid']}；`{attempt['source_directory']}`。")
    lines += ["", "## 最终记录", ""]
    for r in runs:
        lines += [f"- {r['task']['days']} 天：启动 commit `{(r['git'] or {}).get('commit', 'unknown')}`；工作区 dirty=`{(r['git'] or {}).get('dirty')}`；原始目录 `{r['source_directory']}`。"]
    (out / "report.md").write_text("\n".join(lines) + "\n")
    print(str((out / "index.html").resolve()))
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
