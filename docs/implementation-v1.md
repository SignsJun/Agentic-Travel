# Travel Harness v1 实现契约

## 环境与 harness 的边界

环境基底是原始 `WorldEnv`。`ChinaTravelEpisodeEnv` 对它增加 episode 私有分页、已查实体引用、草稿、公开检查和提交结算。独立环境不共享动态状态。

`travel_agent.rollout` 只调度模型和环境，保存模型真正看到的输入输出、异常和训练数据。它不替模型挑选景点、酒店、班次或活动时间。

## Actor 工具

复用 17 个上游领域工具，另有显式 `result_id` 的 `next_page`、`upsert_day`、`get_draft`、`check_draft`、`submit_plan`，共 22 个工具。

管理/逃生入口不向 Actor 暴露：`china_travel_load_query`、`china_travel_list_splits`、`china_travel_world_command`。

模型用紧凑 `entity_ref` 选择实际看到的实体。已查引用在 episode 内一直有效。按天提交紧凑活动，修改是原子的：所有实体与路线可构建后才更新草稿。修改前一天会重建后续天的交通起点与路线。

非城际活动由模型指定开始/结束时间。城际活动的班次时间、价格从对应查询行填入。酒店床型、餐馆/景点价格来自沙盒；票数、房间数和出租车数量可由模型显式指定，默认按公开人数计算。

`transport_mode` 由模型指定，环境调用原生 `goto` 确定路线。模型可以先查询 `goto`，也可根据 `upsert_day` 返回的真实到达时间修正草稿。

每轮只允许一个动作。多工具回复全部拒绝、逐个回复工具错误；这一规则与单动作环境一致。所有被拒绝尝试计入预算，避免无限重试。

## Observation

稳定字段为 `observation_version`、`task_public`、`episode`、`last_action_result`、`draft_summary`、`known_entities`、`public_check`、`available_actions`。

原生 DataFrame 结果显式分页，每页 5 个实体，附原始总量和 `has_next`。保留整页的可操作引用和主要属性，只省略坐标、英文酒店别名。没有静默截掉候选 ID。

草稿摘要只统计已填写项目的费用。它不保证尚未填写的后续项目也满足预算。完整草稿可以显式读取。

输入通过公开字段白名单投影。可执行 DSL、seed plan、私有偏好和终局评分不进入 Actor 消息。`check_draft` 调用官方公开沙盒事实检查，返回具体冲突，不计算或暴露隐藏题目 DSL 的分数。

当前保留完整消息历史，以字符预算防止无界上下文；没有对训练 token 序列做压缩，后续接 veRL 时需用目标 tokenizer 校准精确 token 预算。

## 终止与 reward

`submit_plan(draft_version)` 必须引用当前非空草稿，提交后总是终局。它不会接收另一份临时 itinerary，也不会在失败后继续借助隐藏 scorer 修复。

完成通过标准是官方三个布尔值的交集：schema、commonsense、logical。官方 evaluator 的逐项结果完整保存。

第一版自定义训练奖励 `travel-terminal-v1`：

```text
结构通过、活动 grounding 通过且各天非空：
  reward = 0.2 × commonsense_fraction
         + 0.3 × logical_fraction
         + 0.5 × all_pass
否则：reward = -0.5
```

这个标量是训练建议，不是 ChinaTravel 官方的总分定义。不同有效行程均可得 1，不按与 seed plan 的相似度评分。中间查询和检查不给额外分数。

步数耗尽、未提交就结束是策略失败，保留负反馈；数据/服务/评分异常标为 `infrastructure_invalid`，组内采样不得把它当作正常失败更新策略。

上游 evaluator 使用语言相关全局对象，本版通过锁串行化评分调用。模型请求与环境查询可以按 episode 并发。后续大规模训练宜改为独立评分 worker。

## 测试及本次运行

20 项测试覆盖公开/私有隔离、禁用管理入口、分页与 episode 隔离、跨查询引用、原子修改、原生交通数据、跨天重建、过期提交、终止、预算、检查版本、评分故障分类、SFT mask、组奖励有效性、HTTP 中断重试、凭据脱敏和完整 rollout 导出。

3 道开发题的最终成功轨迹和 4 条同题采样均完成保存动作重放、Actor DSL 隔离检查及上游独立评分比对。最初一次 API 分块传输故障单独保留。

当前不包含已验证的 veRL/GPU trainer，也没有训练权重。目标模型的 tokenizer/template 与在线 rollout logprobs 是下一阶段必须对接并验证的部分。

## 2026-10-19 官方 Overall 复算

三条最终开发行程按上游 `eval_tpc.py` 计算，分别为杭州 98.75、深圳 97.50、上海 95.4206，合并 97.2235/100。7 条已完成路径的有效性、常识和逻辑检查均通过，总分差异来自 DAV、ATT、DDR。

同题四条路径官方 Overall 为 95.6429、96.3214、96.3135、97.0833。当前 reward v1 未包含这三个质量分项，四条均被压成 1.0；不能把缺少训练信号完全归因于任务难度。现有 v1 reward 保持不变，后续若改用官方质量指标应独立版本化。

可通过 `.venv/bin/python scripts/score_saved_plans.py` 重算，完整结果见 官方评分报告（本地生成的 `artifacts/v1-official-evaluation/report.md`）。
