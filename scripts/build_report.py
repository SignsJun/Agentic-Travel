"""Build a self-contained, locally viewable report from real saved trajectories."""

import argparse
from collections import defaultdict
import html
import json
import os
from pathlib import Path

from travel_agent.rollout import write_json
from travel_agent.serialization import dumps
from travel_agent.training import grpo_group_record, require_sandbox_trajectory


def read_runs(roots):
    result = []
    for root in roots:
        for path in sorted(Path(root).rglob("trajectory.json")):
            trajectory = json.loads(path.read_text())
            require_sandbox_trajectory(trajectory)
            trajectory["artifact_dir"] = str(path.parent.resolve())
            trajectory["plan"] = json.loads(path.with_name("plan.json").read_text())
            verification = path.with_name("verification.json")
            trajectory["verification"] = json.loads(verification.read_text()) if verification.exists() else None
            result.append(trajectory)
    return sorted(result, key=lambda t: t["created_at"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", nargs="+", required=True)
    parser.add_argument("--group")
    parser.add_argument("--output", default="artifacts/v1-report")
    args = parser.parse_args()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    attempts = read_runs(args.demo)
    groups = read_runs([args.group]) if args.group else []
    by_task = defaultdict(list)
    for trajectory in attempts:
        by_task[trajectory["task_id"]].append(trajectory)
    final = [records[-1] for records in by_task.values()]
    initial = [records[0] for records in by_task.values()]
    successes = lambda items: sum(bool((t.get("evaluation") or {}).get("all_pass")) for t in items)
    group_record = grpo_group_record(groups) if groups else None
    summary = {"scope": "Development demonstration, not a held-out benchmark. Final task results include explicit retry.",
               "model": final[0]["model_config"]["model"], "task_count": len(final),
               "initial_attempt_successes": successes(initial), "final_successes_including_retry": successes(final),
               "attempt_count": len(attempts), "infrastructure_failures": sum(t["infrastructure_invalid"] for t in attempts),
               "group_samples": len(groups), "group_rewards": group_record["rewards"] if group_record else [],
               "group_has_reward_variance": group_record["has_reward_variance"] if group_record else None,
               "final_results": [{"task_id": t["task_id"], "public_task": t["task_public"], "steps": len(t["steps"]),
                                  "elapsed_seconds": t["elapsed_seconds"], "reward": t["reward"],
                                  "cost": t["steps"][-1]["observation"]["draft_summary"]["estimated_cost_of_filled_items"],
                                  "evaluation": t["evaluation"], "verification": t["verification"],
                                  "attempts": len(by_task[t["task_id"]]), "artifact_dir": t["artifact_dir"]} for t in final]}
    write_json(output / "summary.json", summary)
    (output / "sft.accepted.jsonl").write_text("".join(dumps({"task_id": t["task_id"], "trajectory_id": t["trajectory_id"],
        "messages": t["messages"], "tools": t["tools"], "trainable_roles": ["assistant"],
        "purpose": "development-only teacher demonstration"}) + "\n" for t in final
        if (t.get("evaluation") or {}).get("all_pass") and not t["infrastructure_invalid"]), encoding="utf-8")
    if group_record:
        (output / "grpo.groups.jsonl").write_text(dumps(group_record) + "\n", encoding="utf-8")
    lines = ["# Travel Harness v1：真实运行结果", "", f"模型：`{summary['model']}`。环境：原始 ChinaTravel WorldEnv + episode 草稿封装。", "",
             f"开发题首轮 {successes(initial)}/{len(final)} 通过；包含显式重试后的最终结果 {successes(final)}/{len(final)} 通过。",
             f"共保留 {len(attempts)} 次尝试，其中 {summary['infrastructure_failures']} 次为基础设施故障。该集合是开发演示，不是留出 benchmark。", "",
             "| 任务 | 轮数 | 耗时 | 行程费用 | Schema / 常识 / 逻辑 | Reward |", "| --- | ---: | ---: | ---: | --- | ---: |"]
    for t in final:
        public, e = t["task_public"], t.get("evaluation") or {}
        cost = t["steps"][-1]["observation"]["draft_summary"]["estimated_cost_of_filled_items"]
        checks = " / ".join("通过" if e.get(k) else "失败" for k in ("schema_pass", "commonsense_pass", "logical_pass"))
        lines.append(f"| {public['start_city']}→{public['target_city']} {public['days']}天 | {len(t['steps'])} | {t['elapsed_seconds']:.1f}s | ¥{cost:.2f} | {checks} | {t['reward']:.3f} |")
    lines += ["", "## 验证与保留的限制", "",
              "- 成功轨迹逐步重放，并通过上游 `evaluate_one` 独立复评；详情见各任务 `verification.json`。",
              "- Actor 消息检查未发现私有 DSL 字段或约束代码；终局奖励与评分保存在独立 info，不作为工具 observation。",
              "- 深圳首轮出现 HTTP 分块响应提前中断，记录保留；补充传输错误重试后重新运行成功。",
              "- 初版模型首轮经常并行请求多个工具，运行时全部拒绝后模型改为单动作；没有静默执行或丢弃额外工具。",
              "- 费用、交通和开放时间使用冻结沙盒，不能视作现实旅行报价。",
              "- 当前未执行 SFT 或 GPU 上的 GRPO 权重训练；提供真实轨迹、assistant-only SFT 数据边界与组采样接口。", ""]
    if group_record:
        lines += ["## 同题四轨迹采样", "", f"奖励：`{group_record['rewards']}`。组内奖励差异：`{group_record['has_reward_variance']}`。",
                  "若组内奖励相同，标准 GRPO 没有有效的组内相对优势；需要更难任务或课程分布，不能据此声称已经能有效训练。", ""]
    lines += ["## 查看与重跑", "", "- [交互报告](report.html)", "- [机器可读汇总](summary.json)",
              "- [开发演示 SFT 消息](sft.accepted.jsonl)", ""]
    for t in final:
        rel = os.path.relpath(t["artifact_dir"], output)
        lines.append(f"- `{t['task_id']}`：[行程]({rel}/plan.json)、[轨迹]({rel}/trajectory.json)、[独立复评]({rel}/verification.json)")
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Embed only public interaction, plan, and result metrics. Never embed oracle tasks or credentials.
    browser_data = {"summary": summary, "runs": [{"task_id": t["task_id"], "task_public": t["task_public"],
        "steps": [{"turn": s["turn"], "action": s["action"], "observation": s["observation"],
                   "accepted": s["info"]["accepted"], "model_seconds": s["model_seconds"]} for s in t["steps"]],
        "plan": t["plan"], "elapsed_seconds": t["elapsed_seconds"], "reward": t["reward"],
        "evaluation": t["evaluation"], "verification": bool(t["verification"]),
        "artifact_dir": os.path.relpath(t["artifact_dir"], output)} for t in final]}
    document = HTML.replace("__REPORT_DATA__", dumps(browser_data).replace("<", "\\u003c"))
    (output / "report.html").write_text(document, encoding="utf-8")
    print(str(output / "report.html"))


HTML = r'''<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Travel Harness v1 · 真实运行报告</title>
<style>
:root{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;color:#142b3a;background:#f3f6f8}*{box-sizing:border-box}body{margin:0}main{max-width:1260px;margin:auto;padding:38px 28px}header{display:flex;justify-content:space-between;gap:24px;align-items:center}small,.muted{color:#687e8b}h1{font-size:32px;letter-spacing:-1px;margin:8px 0}h2{font-size:20px;margin:0 0 18px}p{line-height:1.7}.eyebrow{font-size:12px;letter-spacing:3px;color:#187d79;font-weight:700}.tag{padding:7px 12px;border-radius:20px;background:#dcefeb;color:#12695a;font-size:12px}.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:28px 0}.metric,.card{border:1px solid #dce5ea;background:white;border-radius:14px;padding:22px}.metric strong{font-size:30px;display:block;margin:6px 0}.note{background:#fff7e7;border:1px solid #ecdfbe;padding:14px 18px;border-radius:10px;font-size:13px;line-height:1.7}.tabs{display:flex;gap:10px;margin:26px 0 18px;flex-wrap:wrap}button{font:inherit;cursor:pointer;border:1px solid #d1dde3;background:white;border-radius:9px;padding:11px 16px;color:#395563}button.active{background:#173e50;color:white;border-color:#173e50}.grid{display:grid;grid-template-columns:1fr 1.3fr;gap:18px;align-items:start}.wide{grid-column:1/-1}.checks{display:flex;gap:7px;flex-wrap:wrap;margin:16px 0}.badge{font-size:12px;padding:6px 9px;background:#e7f4ee;color:#247350;border-radius:5px}.bad{background:#fbe9e6;color:#a54a3c}table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:10px;text-align:left;border-bottom:1px solid #e9eef1;vertical-align:top}th{color:#687e8b;font-weight:500}.day{margin:24px 0 8px;font-size:14px}.timeline{display:flex;gap:5px;flex-wrap:wrap;margin-bottom:18px}.step{min-width:34px;padding:8px 10px;font-size:12px;border:0;background:#e6eff7;color:#356079}.step.edit{background:#f9e9cf;color:#916224}.step.check{background:#eee7f7;color:#7850a1}.step.finish{background:#dcefeb;color:#12695a}.step.rejected{background:#fbe3df;color:#9c4638}.step.selected{outline:2px solid #183e50;outline-offset:2px}.event-title{font-size:15px;font-weight:600}.code{background:#f5f8fa;border-radius:8px;max-height:460px;overflow:auto;padding:15px;font:12px/1.65 SFMono-Regular,Consolas,monospace;white-space:pre-wrap;word-break:break-word}.links a{font-size:13px;color:#20756f;text-decoration:none;margin-right:18px}.statsline{display:flex;gap:20px;font-size:13px;margin:15px 0}details{margin-top:12px}summary{cursor:pointer;color:#52717d;font-size:13px}footer{font-size:12px;color:#758c97;margin-top:24px;line-height:1.8}@media(max-width:850px){.grid{grid-template-columns:1fr}.metrics{grid-template-columns:repeat(2,1fr)}header{display:block}main{padding:22px 16px}h1{font-size:27px}}
</style>
<main><header><div><div class="eyebrow">WORLDENV → OBSERVATION → ACTION</div><h1>Travel Harness v1</h1><p class="muted">DeepSeek 在 ChinaTravel 中逐步构建、检查和提交行程</p></div><div class="tag">真实 API · 真实沙盒 · 官方复评</div></header>
<div class="metrics" id="metrics"></div><div class="note" id="note"></div><nav class="tabs" id="tabs"></nav>
<section class="grid"><div class="card"><h2 id="title"></h2><p id="query"></p><div class="checks" id="checks"></div><div class="statsline" id="stats"></div><div class="links" id="links"></div><div id="itinerary"></div></div>
<div class="card"><h2>观察与动作时间线</h2><p class="muted" style="font-size:13px">点击步骤，查看模型动作及它收到的完整公开 observation。</p><div class="timeline" id="timeline"></div><div class="event-title" id="event-title"></div><pre class="code" id="action"></pre><details open><summary>模型实际看到的 observation</summary><pre class="code" id="observation"></pre></details></div>
<div class="card wide"><h2>后训练准备</h2><p id="group"></p><p class="muted" style="font-size:13px">已提供真实交互轨迹、独立 episode、终局奖励和 assistant-only SFT 数据边界。当前没有执行 SFT 或 GRPO 参数训练。四轨迹来自同一开发题，仅用于检查采样接口与奖励信号。</p></div></section>
<footer>费用和路线均来自冻结的 ChinaTravel 沙盒，并非实时旅行报价。终局评分仅在训练/评估侧保存，未反馈给 Actor。<br>源码固定于 ChinaTravel f445e001 · 模型 deepseek-flash · 开发日期 2026-10-18</footer></main>
<script>
const data=__REPORT_DATA__; const el=id=>document.getElementById(id); const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const s=data.summary;el('metrics').innerHTML=[['最终开发题通过',`${s.final_successes_including_retry} / ${s.task_count}`,'包含显式重试'],['首轮通过',`${s.initial_attempt_successes} / ${s.task_count}`,'故障也保留在分母'],['同题采样',`${s.group_samples} 条`,'独立 episode 状态'],['奖励组内差异',s.group_has_reward_variance?'有':'无','决定是否有 GRPO 相对优势']].map(x=>`<div class="metric"><small>${x[0]}</small><strong>${x[1]}</strong><small>${x[2]}</small></div>`).join('');
el('note').textContent=`这是 ${s.task_count} 道开发演示题，不是留出 benchmark。共保存 ${s.attempt_count} 次尝试，包含 ${s.infrastructure_failures} 次传输故障；重试后成功不覆盖原始失败。`;
el('group').textContent=`同题四条轨迹的终局奖励为 ${JSON.stringify(s.group_rewards)}。${s.group_has_reward_variance?'存在组内奖励差异，可用于继续分析相对优势。':'当前奖励全部相同，标准 GRPO 对这个组没有有效的相对优势；下一阶段应扩大难度与任务分布。'}`;
let current=0;el('tabs').innerHTML=data.runs.map((r,i)=>`<button onclick="selectRun(${i})" id="tab${i}">${esc(r.task_public.target_city)} · ${r.task_public.days}天</button>`).join('');
function selectRun(i){current=i;const r=data.runs[i],q=r.task_public;data.runs.forEach((_,j)=>el('tab'+j).classList.toggle('active',i===j));el('title').textContent=`${q.start_city} → ${q.target_city} · ${q.days} 天`;el('query').textContent=q.nature_language;el('checks').innerHTML=[['schema_pass','Schema'],['commonsense_pass','常识'],['logical_pass','任务逻辑']].map(([k,v])=>`<span class="badge ${r.evaluation?.[k]?'':'bad'}">${v} ${r.evaluation?.[k]?'通过':'失败'}</span>`).join('')+`<span class="badge">重放复评 ${r.verification?'已验证':'待验证'}</span>`;el('stats').innerHTML=`<span>${r.steps.length} 轮交互</span><span>${r.elapsed_seconds.toFixed(1)} 秒</span><span>Reward ${r.reward.toFixed(3)}</span>`;el('links').innerHTML=[['plan.json','完整行程'],['trajectory.json','原始轨迹'],['verification.json','独立复评']].map(([f,n])=>`<a href="${esc(r.artifact_dir)}/${f}" target="_blank">${n} ↗</a>`).join('');el('itinerary').innerHTML=r.plan.itinerary.map(d=>`<h3 class="day">DAY ${d.day}</h3><table><thead><tr><th>时间</th><th>活动 / 地点</th><th>含接驳</th></tr></thead><tbody>${d.activities.map(a=>`<tr><td>${esc(a.start_time)}<br>${esc(a.end_time)}</td><td>${esc(a.position||a.start+' → '+a.end)}<br><small>${esc(a.type)}</small></td><td>¥${(a.cost+a.transports.reduce((v,t)=>v+t.cost,0)).toFixed(2)}</td></tr>`).join('')}</tbody></table>`).join('');el('timeline').innerHTML=r.steps.map((x,j)=>`<button class="step ${!x.accepted?'rejected':x.action.name==='upsert_day'?'edit':x.action.name==='check_draft'?'check':x.action.name==='submit_plan'?'finish':''}" id="step${j}" title="${esc(x.action.name)}" onclick="selectStep(${j})">${x.turn}</button>`).join('');selectStep(0)}
function selectStep(j){const r=data.runs[current],x=r.steps[j];r.steps.forEach((_,k)=>el('step'+k).classList.toggle('selected',j===k));el('event-title').textContent=`第 ${x.turn} 轮 · ${x.action.name} · ${x.accepted?'已执行':'已拒绝'} · 模型 ${x.model_seconds}s`;el('action').textContent=JSON.stringify(x.action.arguments,null,2);el('observation').textContent=JSON.stringify(x.observation,null,2)}selectRun(0);
</script></html>'''


if __name__ == "__main__":
    main()
