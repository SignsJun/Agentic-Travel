# ChinaTravel × Shopping GRPO：源码对照与环境、Harness 设计草案

调研日期：2026-10-18。本文区分源码事实、设计建议和待验证项，目前没有实现训练系统。

已确认的方向：

- **ChinaTravel 的 `WorldEnv` 对应 Shopping GRPO 的 shopping env。** 环境层与环境层对应，harness 层与 harness 层对应。
- 第一版采用 **逐步维护行程草稿，再提交**，由用户在本次讨论中确认。
- 复用 ChinaTravel 的环境数据、查询工具和官方评估器；参考 Shopping GRPO 构建 observation → action → observation 的交互与后训练接口。

## 1. 调研版本与范围

| 项目 | 本次实际阅读的默认分支快照 | 重点阅读内容 |
| --- | --- | --- |
| ChinaTravel | `f445e0011f42594fcc29b8c752ece06ded9a8218` | WorldEnv、领域 API、agent_env、查询加载、schema/commonsense/DSL 评估、合成任务生成 |
| Shopping GRPO | `dc6c9af8e48c8e6325101b39d1d20060f69e4221` | 内嵌 ShopSimulator、HTTP client、tools/actions、observation/projection、rollout、SFT mask、veRL AgentLoop、session、reward、动态采样 |

源码入口：[ChinaTravel 快照][ct-root]；[Shopping GRPO 快照][shop-root]。下面的链接固定到这些 commit，避免后续仓库更新使结论失去依据。

本次完成源码阅读及轻量检查，没有下载 ChinaTravel 沙盒、启动模型服务、跑真实环境完整 episode 或执行 SFT/GRPO。对性能的描述是机制分析，没有端到端吞吐实测。

## 2. 正确的对应关系

| 层次 | Shopping GRPO | ChinaTravel 方案 |
| --- | --- | --- |
| 环境核心 | 内嵌 ShopSimulator：商品、页面、规格、购买状态 | **WorldEnv**：景点、酒店、餐馆、交通、POI、查询结果与分页 |
| 环境里的任务状态与结算 | 当前页面、选中规格、终局及 Reward v3 | 围绕 WorldEnv 增加 episode 状态、行程草稿、检查与终局结算 |
| 环境调用接口 | `ShopAgentEnv.reset / step / release` | 同样生命周期的 ChinaTravel 环境适配接口 |
| 模型可见协议 | tools、structured observation、projection、action guard | Travel tools、structured observation、projection、action guard |
| 推理/采集 harness | `evaluation/rollout.py` | Travel rollout，输出统一轨迹 |
| RL harness | `ShoppingToolAgentLoop` + tools + session | Travel ToolAgentLoop + tools + session |
| 评分依据 | ShopSimulator 确定性 Reward v3 | ChinaTravel 官方 schema、commonsense、hard constraints 与可选 preference |

**WorldEnv 仍是环境基底。** 新增的 episode 封装把它组织为可训练的任务环境，不另造一份旅游数据库或替代 planner。行程草稿、已查询证据、状态转移和终局评分属于环境语义；harness 负责模型调用、交互调度、轨迹、token mask 与训练框架接入。

源码依据：[Shop 环境 client][shop-client]、[Shop 内嵌环境来源][shop-embedded]、[WorldEnv][ct-world]。

进一步下钻到 shopping env 本体：服务通过 `pack_api.py` 分配环境 slot，实际交互类是 `WebAgentTextEnv`，它的 `step()` 把 action 交给 `SimBrowser/SimServer`，session 保存当前商品、选项、页面、搜索进度与终局；购买时在环境内调用 `evaluate_purchase`。因此与 WorldEnv 对照的具体对象是这套环境实现，不是外层 `ShoppingToolAgentLoop`。[环境服务][shop-pack]、[WebAgentTextEnv][shop-text-env]

Shop 环境同时返回公开 `observation_state` 与私有 reward/goal 等状态；harness 选择公开 observation 渲染后交给模型。Travel 同样要显式划分环境结果的公开与私有部分，不能把整个 HTTP 返回体直接变成 tool observation。[环境 API][shop-agent-api]、[公开状态构造][shop-public-state]

## 3. Shopping GRPO 实际如何运行

一条训练轨迹的主要调用链是：

```text
ShoppingToolAgentLoop.run(task_id)
  → ShopSimulatorSession.start(task_id)
  → ShopAgentEnv.reset(task_id)，租用独立 env_idx
  → 模型生成一个标准 tool call
  → ShopSimulatorTool.execute
      → 基于最新可见 observation 做 action guard
      → tool_call_to_action 转成 search[...] / click[...] / finish[...]
      → ShopAgentEnv.step(action)
      → render_structured_observation
  → AgentLoop 投影 observation 并更新 latest_observation
  → 下一轮模型决策
  → 环境终局，校验终局 Reward v3
  → 输出 reward_score、动作与诊断信息
  → finally 释放环境租约
```

`ContextVar` 隔离并发 coroutine 的环境和运行状态，阻塞 HTTP 请求通过 `asyncio.to_thread` 执行。[session 源码][shop-session]、[工具执行源码][shop-adapter-tools]、[AgentLoop 源码][shop-loop]。

值得复用的机制：

1. **一份工具定义。** 工具 schema 和环境动作映射放在同一模块，训练适配器复用；工具参数禁止额外字段。[tools][shop-tools]
2. **结构化公开状态。** 先生成稳定的 observation，再交给模型；渲染器检查版本和部分禁止字段。搜索结果里的商品必须与可操作目标一致。[observation][shop-observation]
3. **动作检查绑定可见状态。** 商品、规格、按钮取自最新 observation，错误动作先返回可解释反馈。[actions][shop-actions]
4. **投影保留可操作目标。** 对标题和正文做压缩，保留商品 ID、导航和操作 footer，记录压缩统计。[projection][shop-projection]
5. **环境终止才结算。** 生成一段最终文字不自动代表环境任务完成，奖励由环境终局结果提供。[AgentLoop][shop-loop]
6. **SFT 只训练 assistant。** system/user/tool observation 的 label 为 `-100`，实际训练 assistant 回合包含的 token。若 assistant 同时含普通文字，它也会被训练，因此是否保留这些文字是数据契约的一部分。[SFT dataset][shop-sft]
7. **GRPO 诊断组内信号。** 当前配置每题 4 条 rollout、8 个 agent worker；动态采样检查组内 terminal utility 是否有差异，并对无效组进行处理，重采样次数有上限。[配置][shop-config]、[动态采样][shop-sampling]

需要保留的区别：

- 模型会利用用户需求及历史交互，不是只看最后一条 observation 的无记忆策略。最新 observation 决定当前页面动作是否合法，历史仍可用于比较候选。
- 当前 agent-loop 配置的 `context_compaction_enable=false`。仓库有压缩实现，不能据此说正式配置始终会自动裁掉旧历史。[AgentLoop 配置][shop-loop-config]
- 评估 rollout 对多工具回复只保留第一条调用；训练 AgentLoop 遇到多条则终止轨迹。这是两条路径的实际差异。Travel 应统一规则并记录全部拒绝尝试。[rollout][shop-rollout]、[AgentLoop][shop-loop]
- “高效”主要来自受控观察、动作和并发生命周期；具体 GPU 参数、单步生成上限与 35 步限制并非可直接迁移的常数。

## 4. WorldEnv 现成提供了什么

`WorldEnv` 包含六类组件：`Attractions`、`Accommodations`、`Restaurants`、`IntercityTransport`、`Transportation`、`Poi`。数据是离线沙盒；`goto` 查询交通方案，不会让 agent 在地图中实际移动。[WorldEnv][ct-world]、[交通 API][ct-transport]

可复用的查询包括：

- 景点：字段、类型、筛选、附近景点、营业时间；
- 酒店：字段、筛选、附近酒店；
- 餐馆：字段、菜系、菜品、筛选、附近餐馆、营业时间；
- 城际交通：列车/航班及出发时间；
- 市内交通：步行、地铁、出租车；
- POI：坐标查询；
- 结果分页。

`agent_env` 已将这些能力包装为结构化 JSON schema，支持 MCP、Chat Completions 与 Responses 工具格式。本次枚举得到 21 个工具，其中包含 3 个通用入口：`china_travel_world_command`、`china_travel_list_splits`、`china_travel_load_query`，其余为领域查询与分页。[tools][ct-tools]、[adapter][ct-adapter]、[runtime][ct-runtime]

`WorldEnv` 的现有动态状态主要是 `results` 和分页；`reset()` 清空查询结果。它没有与购物页面/已选规格类似的行程草稿，也没有逐任务 `step → reward/done` 契约。因此要补的是围绕 **同一个 WorldEnv** 的任务状态与生命周期。

原有 `agent_env/scripts/solve_script_with_harness.py` 的作用是载入题目、启动 OpenCode/Codex、从输出提取最终 JSON，再调用官方评估器。它适合已有通用 agent 运行 benchmark，但尚未提供 Shopping GRPO 那种由项目控制每个 assistant/tool 回合的 RL 接口。[现有 harness][ct-harness]

## 5. 复用时已经发现的接口边界

### 5.1 并发与分页必须按 episode 隔离

现有 HTTP server 使用进程级 `ADAPTER`；`WorldEnv.next_page()` 操作 `results[-1]`。多个任务共享一个 adapter 时，“上一条结果”可能属于另一个任务。这是代码结构带来的并发风险，本次没有执行并发压测。[HTTP server][ct-http]、[WorldEnv][ct-world]

建议：每条 episode 拥有自己的草稿、分页游标、证据索引和终局状态。静态数据可在 worker 内加载和复用，但查询结果历史不可跨 episode 共享。可以先用进程内调用降低复杂度，之后按需增加带 `episode_id` 的 HTTP 服务。

进一步建议给查询结果分配 `result_id`，翻页显式指定结果；原生无参 `next_page()` 可由 session 映射到本 episode 最近的可分页结果。单次 CLI 进程不会天然保留上一次进程的分页状态。

### 5.2 不把全部管理工具暴露给 actor

`china_travel_load_query` 接受 `oracle_translation` 参数。如果把原始工具集原封不动交给 actor，actor 可以请求加载 oracle 字段。训练时由任务管理侧载入 query，actor 只能看到公开投影，不能调用这种管理入口。[工具 schema][ct-tools]、[查询加载][ct-loader]

公开输入采用字段白名单，而非只删除几个已知键：隐藏 `hard_logic*`、`preference_py`、seed plan、seed 路径和私有审计元数据。自然语言需求与参与者原本可见的字段才进入 observation。

### 5.3 公开数据不必然带有可执行评分标注

官方说明部分公开比赛 query 不含 evaluator-only oracle。读取公开 query 成功，不意味着可以调用 `evaluate_hard_constraints_v2`：该函数需要 `hard_logic_py`。应先核对所选训练/验证 split 是否具有合法可用的标注。[数据说明][ct-root]、[hard evaluator][ct-hard]

### 5.4 评估器语言状态需要隔离

commonsense、hard constraint 等模块有语言相关全局工具引用和缓存。并发混用中英文时不应默认线程安全。第一版建议固定语言 worker，并用独立进程执行官方 evaluator；以后再考虑把它改造成显式上下文对象。[commonsense 实现][ct-common-core]、[hard 实现][ct-hard-core]

### 5.5 不把传输成功当作业务成功

部分底层查询以字符串返回“Key not found.”等信息，外层可能仍包装为调用成功。适配层需区分 `empty_result`、`invalid_argument`、正常结果与基础设施故障，避免让模型误以为所有 `success=true` 都意味着查到了有效实体。[景点 API][ct-attractions]、[adapter][ct-adapter]

## 6. 建议的环境和 harness 边界

下面的 `ChinaTravelEpisodeEnv` 为拟议名称，表示对 WorldEnv 的 episode 封装，不是新造的环境数据源。

```mermaid
flowchart TB
  A[Policy 模型] --> H[Travel Harness / AgentLoop]
  H -->|一个结构化 action| E[ChinaTravelEpisodeEnv]
  E --> W[WorldEnv 查询工具与沙盒]
  E --> D[episode 私有状态：草稿、分页、公开证据]
  E --> C[公开草稿检查]
  E -->|submit 时结算| V[官方 evaluator 与私有任务标注]
  E -->|公开 observation| H
  V -->|reward 与评估明细，仅训练或评估侧可见| H
```

建议环境 API：

```python
reset(task_id, seed=None) -> ResetResult
step(action) -> StepResult
close() -> None
```

`StepResult` 将 `observation` 与 `reward/info` 分开。harness 只把公开 observation 放进模型消息；奖励明细、DSL 与私有任务字段不能序列化进 tool message。

环境负责：执行 WorldEnv 查询；维护草稿与版本；管理证据和分页；检查工具参数与状态前置条件；判断终局；调用官方 evaluator 结算。

harness 负责：模型消息与工具 schema；每轮单动作调度；observation 的预算投影；上下文预算；异常恢复和资源释放；完整事件记录；SFT 导出与 veRL 接入。环境返回的业务规则应由所有 harness 路径统一执行，避免推理与训练各写一份。

## 7. 已确认方向下的 action 与 observation 草案

### 7.1 action：保留查询能力，增加少量草稿操作

查询层先直接适配现有领域 API，不急于重做一套搜索系统。面向模型的字段类型、筛选条件和查询结果统一序列化。

草稿操作建议从以下候选收敛：

| action | 语义 | 设计理由 |
| --- | --- | --- |
| `set_plan_meta` | 设置人数、出发地、目的地等草稿头字段 | 与官方 JSON 的顶层字段一致 |
| `upsert_day` | 创建或替换某一天的活动和交通 | 以“天”为初始事务边界，兼顾修改能力与调用数量 |
| `get_draft` | 获取草稿或指定某天的细节 | observation 可只展示摘要，完整内容可显式取回 |
| `check_draft` | 检查当前草稿的公开可计算问题 | 提供可以修正的 observation，不调用隐藏题目评分作为提示 |
| `submit_plan` | 提交当前草稿版本，进入终局 | 类似 `buy_now` 的终止语义，提交对象就是当前草稿 |

这里的名字与“按天更新”粒度仍是设计建议；已确认的是逐步维护草稿。若整天 JSON 导致生成过长，或局部修复过于频繁，可用小规模轨迹比较按天与按活动更新。避免一开始对每个字段设置单独 action，造成无必要的长 horizon。

`submit_plan` 不重新生成整份 itinerary，直接导出环境持有的草稿，以免最后一步引入新的实体、价格或时间差异。有效的提交总是终局，即使最终行程未通过评估；不可把失败提交自动变成隐藏 verifier 的无限修复循环。参数格式错误则作为非法 action 反馈，并计入尝试预算。

### 7.2 observation：用户需求 + 当前反馈 + 草稿摘要

建议结构：

```text
observation_version
task_public                 用户可见需求
episode                     步数/剩余预算/草稿版本/是否终局
last_action_result          本次查询、草稿修改结果或错误
draft_summary               按天概览、已估费用、已填交通与待补字段
public_checks               最新公开检查及其对应草稿版本
evidence_refs               本 episode 已公开证据的稳定引用
available_actions           当前状态允许的动作名与必要前置条件
```

原始结果可能很大，不能每轮都拼进完整历史、全量数据库和整份行程。常规步只显示新结果与草稿摘要；详细日程通过 `get_draft` 取回。

预算投影保留当前页所有可操作实体引用以及其必要决策字段，如价格、营业时间、推荐游览时长；空间不足时优先缩小显式分页，而不是静默删掉仍被声明为可操作的候选。

费用字段必须区分“当前草稿已估费用”和“完整行程总价”，说明是否包含未填项目；金额与人数、票数、房间数的解释必须与官方 evaluator 一致。不能让一个未完成草稿的低成本看起来已经满足总预算。

### 7.3 Travel guard 的规则不能机械照搬购物页面

购物的“最新页面可以点什么”与旅游的“已经查到哪些实体和路线”不同。Travel 的行程可以继续引用本 episode 之前查询过的酒店、景点和交通。稳定 `entity_ref / route_ref` 与草稿版本应跨查询保留；仍需在 observation 或显式查询中可检索。

用户需求里直接给出的实体名也可作为查询输入，不能要求模型先从一张当前列表中找到它才能查询。对实体的存在性、时间、价格判断应使用 WorldEnv/官方数据。

如果规定“未被查询过就不能写入行程”，这会新增一项交互协议约束。可以用于过程训练，但必须与官方行程有效性分开报告，不能把它冒充 ChinaTravel 原始 benchmark 规则。

## 8. 检查反馈与 RL reward

### 8.1 检查工具反馈什么

第一版建议公开检查限于：字段和类型、实体是否在公开沙盒中、显式时间冲突、交通衔接、营业时间、数量及费用计算。返回结构化错误位置和事实，例如第几天的哪项活动、哪个字段缺失，以及查询到的营业时间。

未完成草稿要区分 `incomplete` 与 `invalid`。缺少后续天数并不表示当前已填的一天必然错误；但提交时仍以完整 itinerary 的官方规则判断。

不在交互中返回隐藏 `hard_logic_py`、其逐项通过率、未公开偏好评分或 seed plan。若后续希望研究 verifier feedback，应另设明确协议并单独评估。

### 8.2 奖励从官方可执行检查中取信号

官方已经有三个主要层次：

- schema：行程 JSON 的结构与字段；
- commonsense：实体 grounding、活动与交通时间、空间衔接、酒店和用餐等；
- hard constraints：对该任务的 `hard_logic_py` 逐项执行。

最终成功保留官方交集：`schema_pass && commonsense_pass && logical_pass`。偏好可作为额外质量指标。[schema][ct-schema]、[commonsense evaluator][ct-common]、[hard evaluator][ct-hard]、[单题评估调用][ct-harness]

不直接搬 Shopping Reward v3 的类别、预算和 gold ASIN 规则。旅游任务通常有多份有效行程；可行 seed plan 能证明任务可满足，但不是唯一答案。

训练奖励先记录组件向量，再根据试跑分布选择标量。候选组件是 schema、实体 grounding、常识通过比例、硬约束通过比例、完整成功标志、可选偏好分。

候选思路是：无结构/空行程/伪造实体不能靠部分逻辑真值获得高奖励；通过基本结构与 grounding 后保留部分满足信号，完整成功给更高奖励。具体权重先不锁定，应先确认同题多条 rollout 能产生有意义的差异。

其他约束：

- 首版可先只结算终局 reward；修改草稿和调用检查不自动加分，避免反复检查刷奖励。
- 先观测步数、token、重复行为，再决定是否添加小幅效率成本，避免过早鼓励草率提交。
- 模型造成的非法动作、循环和预算耗尽属于策略结果，应与沙盒缺失、服务失败、评分系统故障分开。基础设施故障不能简单当作模型的零分失败混入训练。
- official evaluator 部分执行异常会折叠成约束失败；训练适配器应保留独立诊断，避免数据/DSL 问题无声污染 reward。

## 9. 为 SFT 和 GRPO 预留的轨迹契约

轨迹至少记录：

```text
task_id / trajectory_id / seed / group_id
environment_commit / sandbox_hash / task_hash
tool_schema_version / observation_version / reward_version
public messages（模型实际看到的输入与输出）
raw observation（隔离保存，不直接作为训练消息）
action attempt / action accepted / rejection reason
draft_version_before / draft_version_after
projection metadata / token counts / latency
terminated / truncated / termination_reason
private terminal metrics / reward components
```

SFT 从真实环境执行轨迹导出，mask 掉 system/user/tool；仅有 seed plan 不能证明模型曾执行过相应查询和修改动作。可以用 seed plan 帮助教师规划，但采集过程必须真实执行并验收。

GRPO 同题多条 rollout 使用相同任务与沙盒、独立 episode 状态。接入 veRL 时复用其模型生成能力，在环境生命周期、observation 和终局 reward 边界做适配；不需要复制 trainer。

训练、教师采集、验证和正式评估共享同一个环境 action/observation/终止契约。推理端和 RL 端若需要不同的 tokenizer 接入，可以使用薄适配器，但必须对同一公开状态产生等价观察与动作判定。

## 10. 数据扩展与实现顺序

ChinaTravel 的 `synthetic_query_generation` 已支持从可行 seed plan 采样约束、生成自然语言，并做 DSL、commonsense 与覆盖率审计。它能帮助构建由简单到复杂的训练任务，不能直接替代 agent 交互轨迹。[合成任务生成][ct-synthetic]

数据划分除了 task_id 零重叠，还应按 `source_plan_uid`、seed plan 与近重复约束组合分组，避免同一份底层行程衍生的问题跨训练和测试。评估集先冻结，后续教师采集和任务生成都应排除。

建议实现顺序：

1. 固定源码、沙盒版本与可评分任务集，核对公开/私有字段。
2. 完成 WorldEnv 的 episode 封装：reset、独立分页、草稿、公开检查、submit、终局评估。
3. 固定 action/observation 契约，接通一个模型的逐步 rollout，保存可回放轨迹。
4. 小规模检查查询可用性、行程导出与官方评估一致性、状态隔离和 reward 分布。
5. 在相同协议下采集教师轨迹、过滤并导出 SFT。
6. 再接 veRL 多轮 GRPO，观察组内 reward 差异及资源预算后确定训练参数。

接下来需要共同收敛的设计只有几项：按天还是按活动更新草稿、公开检查的具体反馈边界、第一版任务语言/难度，以及奖励组件如何标量化。它们都可以在 WorldEnv 基底上实现，不需要改变双方环境层对应关系。

## 11. 本次检查结果与限制

- ChinaTravel `AgentToolRuntime.self_check()` 成功；MCP、Chat 工具、Responses 工具均为 21 个，schema 检查无错误。这验证了协议接入基础，未验证真实数据库查询。
- 当前调研 checkout 没有 `database/` 或 `database_en/`；未声称跑通完整 WorldEnv 或官方端到端评分。
- Shopping 使用 Python 3.13 执行选定的结构化 observation、action、context、tools、client 测试，加一项结构化搜索投影测试：35 项通过。
- 扩大到相关 6 个测试模块共 43 项时：39 项通过，3 项失败、1 项报错，均出现在用旧 `[SEP]` 文本构造结果的 observation projection 测试。当前 `product_ids()` 只识别结构化结果行，旧 fixture 与现行契约存在不一致。此处仅报告复现结果，没有修改上游，也不据此推断当前结构化生产路径必然失败。
- 最初系统 Python 版本过旧，另出现 `zip(strict=True)` 不支持的问题；已更换 Python 3.13 重跑，上述结果采用重跑结果。
- 没有 GPU 训练、真实模型 rollout、吞吐或最终成功率的实测结果。

[ct-root]: https://github.com/LAMDA-NeSy/ChinaTravel/tree/f445e0011f42594fcc29b8c752ece06ded9a8218
[ct-world]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/chinatravel/environment/world_env.py
[ct-tools]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/agent_env/tools.py
[ct-adapter]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/agent_env/adapter.py
[ct-runtime]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/agent_env/runtime.py
[ct-http]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/agent_env/http_server.py
[ct-harness]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/agent_env/scripts/solve_script_with_harness.py
[ct-loader]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/chinatravel/data/load_datasets.py
[ct-schema]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/chinatravel/evaluation/schema_constraint.py
[ct-common]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/chinatravel/evaluation/commonsense_constraint.py
[ct-common-core]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/chinatravel/symbol_verification/commonsense_constraint.py
[ct-hard]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/chinatravel/evaluation/hard_constraint.py
[ct-hard-core]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/chinatravel/symbol_verification/hard_constraint.py
[ct-attractions]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/chinatravel/environment/tools/attractions/apis.py
[ct-transport]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/chinatravel/environment/tools/transportation/apis.py
[ct-synthetic]: https://github.com/LAMDA-NeSy/ChinaTravel/blob/f445e0011f42594fcc29b8c752ece06ded9a8218/synthetic_query_generation/README.zh-CN.md
[shop-root]: https://github.com/SignsJun/shopping-grpo-longhorizon/tree/dc6c9af8e48c8e6325101b39d1d20060f69e4221
[shop-embedded]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/environments/ShopSimulator/EMBEDDED_SOURCE.json
[shop-pack]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/environments/ShopSimulator/shop_env/shop_env/pack_api.py
[shop-text-env]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/environments/ShopSimulator/shop_env/web_agent_site/envs/web_agent_text_env.py
[shop-agent-api]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/environments/ShopSimulator/shop_env/shop_env/shop_agent.py
[shop-public-state]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/environments/ShopSimulator/shop_env/web_agent_site/engine/observation.py
[shop-client]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/environment/client.py
[shop-tools]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/environment/tools.py
[shop-actions]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/environment/actions.py
[shop-observation]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/environment/observation.py
[shop-projection]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/environment/projection.py
[shop-session]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/training/grpo/adapter/session.py
[shop-adapter-tools]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/training/grpo/adapter/tools.py
[shop-loop]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/training/grpo/adapter/agent_loop.py
[shop-rollout]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/evaluation/rollout.py
[shop-sft]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/training/sft/dataset.py
[shop-config]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/configs/grpo.yaml
[shop-loop-config]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/configs/agent_loop.yaml
[shop-sampling]: https://github.com/SignsJun/shopping-grpo-longhorizon/blob/dc6c9af8e48c8e6325101b39d1d20060f69e4221/src/shopping_grpo/training/grpo/dynamic_sampling.py
