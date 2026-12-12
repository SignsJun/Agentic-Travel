# Travel Harness 搭建报告

2026-10-19 · 基于本地源码与真实运行记录。目标是把 ChinaTravel 组织成可反复采样、检查、评分和导出训练轨迹的环境。

**整体结构。** ChinaTravel 的 `WorldEnv` 对应 Shopping GRPO 的 shopping env；其外增加 episode 封装，harness 调度模型与环境。数据、领域查询和官方评估器复用上游。

```mermaid
flowchart LR
    A[Actor 模型] -->|一个工具动作| H[Rollout 调度]
    H --> E[EpisodeEnv：校验与草稿]
    E <-->|查询与交通计算| W[ChinaTravel WorldEnv]
    E -->|公开 observation| A
    E -->|提交后| V[官方评估器]
    V --> L[私有评分与轨迹导出]
```

**模型如何决策。** 输入由用户需求、历史消息和最新 observation 组成。模型直接选择下一工具、实体、活动次序、时间和交通方式；环境根据已查数据填入价格、班次、票数成本和真实路线。每轮只执行一个动作，再把结果交回模型。终局评分只在提交后计算，隐藏约束不会成为途中提示。

| 组件 | 做了什么 | 为什么这样做 |
| --- | --- | --- |
| `WorldEnv` | 查询景点、餐馆、酒店、班次和交通 | 沿用同一沙盒与事实来源 |
| `ChinaTravelEpisodeEnv` | 独立 `reset / step / close`，保存引用、分页、草稿和版本 | 让每条轨迹拥有可重放的任务状态 |
| 22 个工具 | 17 个原生查询，加分页、按天写入、读取、检查、提交 | 保留查询能力，以“天”为修改单位控制调用量 |
| Observation | 公开需求、最新结果、草稿、剩余步数、已见实体和检查摘要 | 给模型足够依据，同时隔离评分私有字段 |
| Rollout | 调用模型、执行动作、保存消息和事件、分类失败 | 推理、教师采样与后续 RL 复用同一交互契约 |

**关键实现。** 查询每页展示 5 条候选，用 `result_id` 明确翻哪次查询；已展示实体分配稳定 `entity_ref`，整个 episode 内有效。`upsert_day` 先构建整天活动及路线，成功才替换草稿；修改前一天会重算后续交通。`submit_plan` 直接提交当前草稿版本，避免最终重新生成整份行程引入差异。

公开任务采用字段白名单；隐藏 DSL、参考答案和终局评分不放入 Actor 消息，管理工具也不向 Actor 暴露。每条轨迹独立持有环境；评分加锁处理上游全局语言状态。当前保留完整消息历史，用步数和字符预算限制长度，尚未实现历史压缩。

**Guard 已实现在哪里。** 保护位于 `rollout.py` 和 `environment.py` 的执行路径中，不是模型权重的一部分，也没有额外的 Guard Agent。

| 检查 | 当前行为 |
| --- | --- |
| 多工具回复、非法工具和参数 | 拒绝执行；失败尝试仍计步 |
| 未展示的实体、实体类型与活动不符 | 拒绝写入草稿 |
| 缺交通方式、原生路线无法计算 | 拒绝整次按天修改，草稿保持原样 |
| 提交版本过期或草稿为空 | 拒绝提交 |
| 时间冲突、营业时间、三餐和景点目标 | 返回检查反馈，**目前不强制阻止提交** |
| 步数或上下文预算耗尽 | 结束轨迹并记录策略失败；基础设施故障单独标记 |

Shopping 的 guard 根据**最新页面**中的商品、按钮和搜索可用状态拦截动作；旅游允许继续引用本 episode 早先查到的实体，因此采用已见引用校验。当前工具列表还没有按状态动态裁剪，提交也不要求最新检查通过：属于已有基础 guard，尚未逐项对齐 Shopping 的状态守卫。[Shopping guard 源码](https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/environment/actions.py)

**这次调整。** 普通观光日尽量 4 个不同景点，最低 2 个；明确轻松、少逛或不观光时按用户需求取舍。三餐优先，不能通过缩短用餐、虚构交通或拆分同一景点凑数。`planning_review` 分开显示最低要求与 4 个景点的差额，作为已有检查的一部分，不新增工具或模型调用。默认数量没有写入官方评估或训练奖励。

同时明确早到与晚返的班次选择，并提醒酒店每晚只记一次收费住宿，日间休息通过时间留白表达。它们都是 Prompt 引导，实际执行情况另行核对。

**本轮试跑。** 上海两天原开发题，DeepSeek `deepseek-flash`；任务及隐藏约束未改。23 轮、129.7 秒完成提交，25 项测试及新旧轨迹重放通过。这是一条开发样例。

| 结果 | 实测 |
| --- | --- |
| 每天沙盒景点数 | 4 / 4，共 8 个不同 POI 条目 |
| 每天早餐 / 午餐 / 晚餐 | 均为 1 / 1 / 1 |
| 住宿 | 仅第一晚 1 条 |
| 官方有效性、DAV、ATT、DDR | 均为 100；官方总分 100，训练 reward 为 1 |
| 独立验证 | 动作重放、私有字段隔离、官方复评一致 |

实际过程体现两种保护：第 3 轮多工具调用被拒绝；第 20 轮检查发现豫园 13:01 才到达、却安排 13:00 开始，模型第 21 轮改为 13:10，第 22 轮检查通过，第 23 轮提交。

满分仍有边界：不同 POI 的游览体验可能重叠，尚未做自动语义去重；第二天晚餐 16:40 开始，官方允许，但早于 Prompt 建议的 17:00。数量达标与完整体验质量分别判断。评分与逐天数据（本地生成的 `artifacts/prompt-v2.3/evaluation-summary.json`） · 完整轨迹（本地生成的 `artifacts/prompt-v2.3/rollouts/m20241028164637595271-s0/trajectory.json`） · 行程（本地生成的 `artifacts/prompt-v2.3/rollouts/m20241028164637595271-s0/plan.json`） · 重放复评（本地生成的 `artifacts/prompt-v2.3/rollouts/m20241028164637595271-s0/verification.json`）。

**评分与后训练。** 官方先评结构、环境常识与隐藏任务约束，再计算景点 DAV、交通 ATT、餐次 DDR 等质量分。当前 `travel-terminal-v1` 奖励只包含约束通过率和完整成功标记，多个质量不同的行程可能都得 1；“尽量 4 个”目前只影响规划提示。

已经保存真实 `messages/tools`、动作、observation、最终计划及评分，提供 assistant-only SFT 标签构造和同题多轨迹奖励诊断。`sft.accepted.jsonl` 目前按官方通过筛选，仍需额外审核偏好与行程质量。后续在线 GRPO 还需对接目标策略的生成/logprobs、tokenizer/template 与训练框架，并另行设计质量奖励；当前没有执行 SFT 或 GRPO 参数更新。

源码入口：[环境与 guard](../src/travel_agent/environment.py) · [工具](../src/travel_agent/tools.py) · [Prompt](../src/travel_agent/prompts.py) · [调度与导出](../src/travel_agent/rollout.py) · [评分](../src/travel_agent/evaluation.py) · [训练数据接口](../src/travel_agent/training.py)。
