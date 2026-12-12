# 双环境：沙盒训练 + Live MCP 出行原型

分支 `feat/live-mcp-travel` 从当前已验证的 harness 与地图展示版本创建。保留 `main` 与沙盒代码；本轮只在功能分支提交，不合并到 main。

| | Sandbox | Live MCP |
| --- | --- | --- |
| 入口 | `travel-agent` / `python -m travel_agent.cli` | `travel-live` / `python -m travel_agent.live.cli` |
| 事实来源 | 固定 ChinaTravel WorldEnv | 社区 12306 MCP、可选高德官方 MCP |
| 时间 | benchmark 中固定时刻表 | 明确 YYYY-MM-DD，带查询时间的快照 |
| 行动 | 查询 → 逐天草稿 → 检查 → 提交 | 同样的 observation → 单工具行动循环，独立工具契约 |
| 评判 | 官方 schema、常识、隐藏任务约束与训练 reward | 证据、日期、时序和缺口检查，reward/evaluation 为 null |
| 训练 | 保留 SFT 导出与 GRPO 分组 | `training_eligible=false`，不导出训练样本 |

## 为什么单独做 Live

实时余票、价格和外部服务会变化，不能用来替代可复现的沙盒 reward。Live 不执行隐藏 DSL，也不会在网络失败时悄悄回退沙盒。SFT/GRPO 继续使用原沙盒；增加 backend 元数据与 `supervised_trajectory` / `grpo_group_record` 来源检查，拒绝 Live 样本。低层 `supervised_example(messages, tools, ...)` 只处理消息编码，无法自行判断来源，训练流程应使用带轨迹校验的入口。

原有沙盒报告/SFT 汇总、重放校验、官方评分和长程报告入口也会在读取 Live 目录时明确拒绝，避免把两类结果放在一起计算。

当前两个环境采用同一交互范式，**工具 schema 尚未完全对齐，尚未验证沙盒训练模型可直接迁移到 Live**。后续可增加统一的车次、POI、路线语义适配层，再做迁移评估；冻结的沙盒交互契约保持稳定。

## 接入了什么

- **铁路**：[Joooook/12306-mcp](https://github.com/Joooook/12306-mcp)，固定 npm `12306-mcp@0.3.10`，通过 stdio 连接。本项目是社区服务，查询 12306 公共接口，不能称为铁路官方 MCP。已实际完成 MCP 握手、工具发现、城市站点解析和带日期的车次查询。
- **市内**：[高德官方 MCP](https://developer.amap.com/api/mcp-server/gettingstarted)，使用 Streamable HTTP。高德已下线通用 SSE 方案，因此没有继续使用旧 SSE 地址。配置 `AMAP_MAPS_API_KEY` 后启用；本机缺少 Key 时记录 `not_configured`，不会声称已查询市内 POI 或道路。
- **SDK**：Python MCP SDK `1.30.0`，放入可选依赖 `.[live]`，默认沙盒不依赖 MCP。支持 stdio 和 Streamable HTTP，两个传输都经过本地真实协议往返测试。
- **酒店**：可选 [LiteAPI 官方 MCP](https://docs.liteapi.travel/reference/mcp-server)。已加入目录、详情、报价白名单和日期 / 人数 / 报价引用检查；还没有 Key，供应商连通及真实库存未实测。申请项与全部 WorldEnv 操作映射见[真实服务接入清单](live-provider-plan.md)。

`config/live-mcp.json` 保存服务启动方式、工具白名单和日期字段。只有明确列出的查询工具进入 Actor 可用工具集；默认没有购票、支付、打车或修改专属地图等动作。工具数据以 observation 返回，不将服务返回的指令提升为系统规则。

首版聚焦直达高铁 / 动车的往返规划，尚未实现中转票组合。MCP 服务即使提供中转接口，也不会自动扩大 Actor 的工具范围。

## 如何运行

```bash
.venv/bin/python -m pip install -e '.[live]'

# 不调用模型，探测真实 MCP 连接与工具
.venv/bin/python -m travel_agent.live.cli probe

# 不调用模型，查询指定日期的往返高铁 / 动车候选
.venv/bin/python -m travel_agent.live.cli query \
  --from-city 南京 --to-city 成都 --date 2026-10-24 --days 3 --people 2

# 模型根据 MCP observation 决策并逐天维护草稿
.venv/bin/python -m travel_agent.live.cli plan \
  --from-city 南京 --to-city 成都 --date 2026-10-24 --days 3 --people 2 \
  --output artifacts/live/nanjing-chengdu-20261024

# 生成本地概览，保留原有沙盒网页
.venv/bin/python scripts/build_live_report.py \
  --run artifacts/live/nanjing-chengdu-20261024
```

日期示例应替换成实际出行日期。本轮约定：3 天从 10 月 24 日起，对应 24/25/26 日，**返程出发日在 26 日**；若列车跨午夜，到达日期另行显示，不将钟点当成同日到达。

铁路预售窗口默认 15 天（含当天），来自[铁路官方预售期说明](https://www.12306.cn/mormhweb/zxdt/202205/t20220531_37508.html)。服务规则可能调整，原型将窗口作为独立参数保留。超窗口表示“尚不能查询”，不等于无票；不得换一个较近日期冒充用户请求。

高德 Key 只放在被忽略的 `.env` 或进程环境中，不发在聊天里，也不写进配置文件：

```dotenv
AMAP_MAPS_API_KEY=你的本地Key
```

自定义配置可保存为 `config/live-mcp.local.json`（已忽略），通过 `--config` 选择。服务只收到配置显式传入的环境变量，不会收到模型 API Key。展开后的密钥会从客户端保存的响应和异常中替换为 `[REDACTED]`。

## Live guard 与结果边界

1. 只暴露白名单工具；每轮一个动作，参数按 MCP schema 校验。车次返回限制为最多 8 条，防止无界上下文。
2. 车次查询日期必须属于请求行程并处于预售窗口；站点需解析到出发地或目的地，拒绝无关路线。
3. 列车与席别必须引用本次已看到的 `live-eXXXX`。证据保留 query ID、来源、查询日期、查询时间、响应散列；票额未知、无票或数量不足不能写入。
4. 日草稿先验证再更新；拒绝错误日期、未知引用和过期版本。提交时检查全部天数、指定日期的往返车次、证据过期、跨天时间冲突和到达前 / 返程后的目的地活动。
5. 票证据默认 30 分钟过期，需要重新查询并更新引用。记录的是报价快照，仍不能保证成交；酒店库存、开放时间与交通缓冲未被完整核实。
6. 未连接地图 MCP 时，市内活动可以作为模型建议保留，环境强制标注 `suggestion_pending_mcp`。提交状态 `proposal_submitted` 仅表示建议提交，不表示整条行程已全部核实或预订。

`artifacts/live/` 保存完整轨迹、查询收据和草稿；`reports/live-mcp-2026-10-21/` 保存公开网页。Git 只管理代码、配置模板、测试与说明，保持生成结果不入库。
