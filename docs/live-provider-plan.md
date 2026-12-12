# WorldEnv 操作如何接到真实世界

核实日期：2026-10-21。目标是把“检索 → 选择 → 路线 → 每日草稿 → 检查”串起来。外部 API 提供事实，MCP 统一调用方式，Live 环境负责实体引用、日期和证据检查，Actor 继续根据 observation 决策。

`config/live-capabilities.json` 覆盖当前全部 17 个 WorldEnv 原生查询工具，测试会比对工具集合，避免遗漏。网页也读取这份映射，分别显示可接能力、本次运行是否连通和剩余缺口。

| WorldEnv 操作 | 真实来源 / 处理方式 | 不能自动等价的字段 |
| --- | --- | --- |
| `attractions_keys/select/nearby/types` | 高德地点、周边、详情与分类 | 历史票价不能当实时票价，POI 名称不保证门票库存 |
| `attractions_id_is_open` | 供应商返回的营业字段，必要时景区官方日期信息 | 缺少节假日或指定日期信息时返回 unknown |
| `accommodations_keys/select/nearby` | 地图找地点；酒店供应商查房型和报价 | 地图酒店 ID 与供应商 hotelId 分开，不能混用 |
| `restaurants_keys/select/nearby/cuisine/with_recommended_food` | 高德餐饮 POI、分类和关键词 | 推荐菜、菜单、人均消费可能缺失，不能伪造等价表 |
| `restaurants_id_is_open` | 实际返回的营业时间 | 同样存在节假日、停业等未知项 |
| `goto` | 高德步行、驾车、公交 / 地铁路线 | 预计耗时不保证未来路况；驾车路线费用不是打车实时报价 |
| `intercity_transport_select` 火车 | 12306 MCP，带乘车日期 | 首版直达往返，未做中转组合 |
| `intercity_transport_select` 飞机 | 待接真实航班报价供应商 | 票价、税费、行李、退改、过期时间不能由火车工具替代 |
| `poi_lat_lon_search` | 地理编码和地点坐标 | 坐标需保留供应商与坐标系，不能混用 WorldEnv / OSM 坐标 |

本地 `next_page/upsert_day/get_draft/check_draft/submit_plan` 属于 harness 行为，不需要采购外部 API。Live 已保留逐天草稿、检查与提交，并增加酒店报价选择；分页、实体类型与训练迁移需要继续对齐，当前两个环境尚不是完全相同的工具 schema。

## 建议先申请哪两个 Key

**第一项：高德开放平台 Web 服务 Key。** 申请入口与步骤见[高德创建应用和 Key](https://lbs.amap.com/api/mcp-server/create-project-and-key)。已有官方 [MCP 接入](https://developer.amap.com/api/mcp-server/gettingstarted)，能覆盖景点、餐厅、酒店地点、地理编码和市内路线，是覆盖最多操作的一项。这里只保证供应商实际返回的字段，不把地图搜索当作酒店库存或菜单报价。

本地配置：`AMAP_MAPS_API_KEY`。代码已能读取；没有 Key 时显示 `not_configured`，拿到后需实际验证工具 schema 与目的城市覆盖。

**第二项：Nuitée / LiteAPI 的酒店 Key。** 它有[官方 MCP](https://docs.liteapi.travel/reference/mcp-server) 和[按日期、人数、房间查询报价的接口](https://docs.liteapi.travel/reference/post_hotels-rates)。[官方入门](https://docs.liteapi.travel/reference/getting-started-1)说明了账号和 Key 的获取方式，可先用测试 Key 验证接入。生产权限及支付资料按供应商要求办理；中国城市与酒店覆盖、价格币种和具体账户权限需要实测，尚不能保证成都每家酒店都有房态。

本地配置：

```dotenv
LITEAPI_API_KEY=你在本地保存的Key
LITEAPI_ENVIRONMENT=test
```

`sand_` 前缀或供应商返回 `sandbox=true` 时强制标记 `provider_test`；不能当真实房态。确认拿到生产权限后才将环境标为 `production`。这里的供应商测试环境也不等于用于 SFT/GRPO 的 WorldEnv 沙盒。

Key 写入被忽略的 `.env`，无需发在聊天中。所有默认启用的酒店工具只有：查酒店、查详情、查房型报价。供应商 MCP 还提供下单相关工具，但本项目白名单不暴露这些动作。

## 酒店怎样真正串入行程

```text
抵达目的地的实际日期 / 时间
  → 查目的城市的供应商酒店目录（hotelId）
  → 按入住、离店、每间房人数和币种查询报价
  → observation 返回 offer_ref + 房型 / 餐食 / 退改 / 费用明细
  → live_select_stay(offer_ref)
  → 检查每晚覆盖、日期冲突、证据过期及测试/生产标记
  → 与车次及每日活动共同保存为出行建议
```

已实现官方 MCP 配置、查询护栏、酒店目录引用、报价规范化与住宿选择，但**还没有 Key，所以酒店外部连通与真实库存尚未实测**。本地协议测试与合约测试只能证明客户端和数据处理逻辑，不能证明供应商已经返回了真实酒店。

报价必须匹配明确的房间分配，例如 `[{"adults":2}]`；带儿童时还需年龄。报价所需国籍要由用户提供，不能根据中文语言推断。可用参数：

```bash
.venv/bin/python -m travel_agent.live.cli plan \
  --from-city 南京 --to-city 成都 --date 2026-10-24 --days 3 --people 2 \
  --hotel-occupancies '[{"adults":2}]' --guest-nationality CN --hotel-currency CNY \
  --output artifacts/live/hotel-enabled-new-attempt
```

`CN` 和房间分配仅为命令示例，实际应按旅客情况填写。选择报价只修改本地草稿，不锁房、不预订。整段住宿报价不会再次乘以人数或晚数；币种不相同也不会静默换算。报价默认最多 15 分钟后失效，需重新查询并选择新引用。

酒店税费、取消政策和餐食保留供应商原字段，缺失信息不填成零。地图酒店位置与供应商酒店需要按其 ID、名称、地址和坐标核实关联，不能仅靠名字相近就绑定为同一家。

## 其他供应商及申请门槛

- [Booking.com Demand API](https://developers.booking.com/demand/docs/getting-started/prerequisites) 面向 Managed Affiliate Partner，需要合作方账号和凭证；查消费者报价应申请 Demand 能力，不是酒店商家同步房态的 Connectivity 能力。
- [Expedia Rapid](https://innovation.expediagroup.com/en-us/solutions/build-your-travel-experience/rapid-api) 官方 FAQ 要求先成为合作方，不宜按“普通个人注册立即有生产 Key”预期安排。
- 国内 OTA 若能提供酒店或航班报价权限，可以按其正式接入文档适配；先确认是可按旅行日期查询的需求侧报价接口，以及测试 / 生产、覆盖城市、配额和凭证要求。
- [Amadeus 官方入口](https://developers.amadeus.com/) 已公告 Self-Service 门户下线，因此没有采用旧教程中“申请免费 Self-Service Key”的方案。

先用高德 + 酒店供应商接通 POI、路线和住宿，再加航班。每接入一类都单独验证并提交，持续保留 WorldEnv 沙盒和训练数据边界。
