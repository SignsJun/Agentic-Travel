# 寻游 · Agentic Travel

输入出发地、目的地、日期和旅行偏好，生成一份可以修改、下载和打印的中文旅行手记。实时规划用铁路和地图服务查证地点与车次，训练和评估使用独立的 ChinaTravel 沙盒。

![广西山水主题旅行手记封面](scripts/assets/guangxi.jpg)

## 在本机启动寻游

准备 Python 3.12 或更高版本，以及带有 `npx` 的 Node.js。在 macOS 或 Linux 上执行以下命令。只使用网页无需下载沙盒数据库。

```sh
git clone https://github.com/SignsJun/Agentic-Travel.git
cd Agentic-Travel
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[live]'
cp -n .env.example .env
chmod 600 .env
```

在本机 `.env` 中填写 `DEEPSEEK_API_KEY` 和高德 Web 服务的 `AMAP_MAPS_API_KEY`。模型与地图调用使用你自己的账户和额度。然后运行以下命令，或在 macOS 上双击 `启动寻游.command`。

```sh
PYTHONPATH=src .venv/bin/python scripts/travel_studio.py --open
```

打开 [本地寻游](http://127.0.0.1:8787/)，端口冲突时可加 `--port 8788`。GitHub 提供源代码，规划服务运行在你自己的电脑上。

- 输入「下周五，两个人从重庆坐高铁去成都三天，想逛菜场和老茶馆」。支持国内两城高铁往返，1 至 7 天、1 至 20 人，往返日期均须在含今天的 15 天内。日期和人数控件优先于描述。
- 新建和修改统一使用 Live Agent Harness。入口模型只提取约束或追问。行程由 `run_plan` 驱动 `LiveTravelEnv`，按 observation 调工具、写入每日安排并检查提交。只用通过检查的 `proposal_submitted` 轨迹渲染 HTML。查询失败可重试，不会切换到模型直接生成或训练沙盒。市内接驳和停留时间仍为建议，住宿仅查地点。
- 在「我的行程」查看进度、下载或修改。城市、出发日期、天数和人数未变时，继续上一份已提交的实时行程，沿用原证据时间并检查是否过期。条件变更或修改旧版草案时，重新运行 Harness。每次另存新版本。请在生成期间保持服务运行。
- 程序仅监听本机。旅行描述会发给已配置的模型，实查会使用铁路和地图服务。历史和生成文件存于被 Git 忽略的 `artifacts/studio/`，不进入训练集。只对外提供本机应用页面、结果和指定静态资源。
- 封面根据目的地和游览点选择，水彩插画会嵌入下载的 HTML。景点照片由浏览器联网从高德加载，离线仍可查看插画和行程正文。

## Agent Harness 与训练沙盒

基于 **ChinaTravel WorldEnv** 的 observation → action → observation 环境与 agent harness。模型查询真实沙盒、逐步维护行程草稿、检查并提交；为教师轨迹、SFT 和后续在线 GRPO 准备同一套交互契约。

已实际使用 DeepSeek `deepseek-flash` 跑通杭州一天、深圳一天和上海两天的开发任务，并逐条重放、调用官方 evaluator 独立复评。

- [Harness 搭建简报](docs/harness-report.md)介绍决策流程、guard 和后训练准备。
- [地图展示说明](docs/report-presentation.md)介绍 3 至 5 天实验的逐日地图和站点详情。
- [三餐与旅行意图 Prompt](docs/prompt-v2.md)说明景点数量目标和偏好处理。
- [源码调研与设计背景](docs/research/chinatravel-shopping-harness-analysis.md)与[实现契约](docs/implementation-v1.md)介绍环境和动作接口。

这是 3 道开发题的演示。首轮 2/3 通过，另一次 API 传输故障保留在记录中；补充重试处理后，重跑深圳成功，最终 3/3 通过。不是留出 benchmark，也没有执行 SFT 或 GRPO 参数训练。

[Live MCP 接入说明](docs/live-mcp.md)介绍了实时规划所用的外部服务。`travel-agent` 继续使用 WorldEnv 沙盒采集 SFT/GRPO 轨迹；`travel-live` 按指定年月日查询外部 12306 MCP，并可选连接高德官方 MCP。实时结果保留来源和查询时间，不计算沙盒官方 reward、不混入训练导出，也不会以沙盒数据替代查询失败的实时数据。

酒店、餐厅、景点、营业时间、航班和市内交通的真实来源映射，以及优先申请的高德 / 酒店 Key，见[真实服务接入清单](docs/live-provider-plan.md)。酒店报价接入代码已准备，尚待 Key 验证；地图酒店地点与实时房型库存分别处理。

2026-10-20 增加同为南京→成都、2 人的 3/4/5 天 human 原题压力试跑：三条均提交，最终官方完整通过 2/3，原始首轮为 1/3；4 天的首次 API 故障与重试分别保留。Git 管理代码、测试、脚本、固定任务输入和开发文档；生成的报告、截图与轨迹仅保留本地。复现与报告生成命令见 [Git 工作流](docs/git-workflow.md)。

## 对应 Shopping GRPO 的结构

```text
Shopping env / ShopSimulator     ↔ ChinaTravel WorldEnv + episode 封装
页面、商品、规格状态             ↔ 查询结果、证据引用、行程草稿
搜索、选择、购买                 ↔ 查询、upsert_day、check_draft、submit_plan
ShopAgentEnv                    ↔ ChinaTravelEpisodeEnv.reset / step / close
购物 rollout / AgentLoop        ↔ travel_agent.rollout
Reward v3                       ↔ 官方评估 + travel-terminal-v1 训练奖励
```

`vendor/ChinaTravel` 固定在 `f445e0011f42594fcc29b8c752ece06ded9a8218`，上游源码未修改。环境调用原生领域 API；城市交通仍通过 `WorldEnv.transportation.goto` 计算。

模型选择实体、次序、活动时间和交通方式。环境只从真实数据填入价格、班次、床型和交通路线，不调用隐藏 planner 代替模型决策。

## 运行沙盒与开发测试

需要 Python 3.12+。本次在 macOS、Python 3.13 上验证，CPU 即可运行环境；模型使用远程 API。

```bash
TRAVEL_PYTHON=python3.13 bash scripts/setup.sh
```

脚本建立本项目 `.venv`、安装依赖、下载并校验官方中文沙盒，生成明确标为开发用途的 3 道演示题。`requirements.lock.txt` 记录本次实测依赖版本。

通过环境变量配置 API：

```bash
export DEEPSEEK_API_KEY='your-key'
export DEEPSEEK_BASE_URL='https://api.deepseek.com'
export DEEPSEEK_MODEL='deepseek-flash'
```

也可参考 `.env.example`，把凭据写在本地 `.env` 并执行 `chmod 600 .env`。`.env` 已忽略，不会出现在轨迹或报告里。

跑一道题：

```bash
bash scripts/run_demo.sh --limit 1 --output artifacts/my-first-run
```

跑全部开发题：

```bash
bash scripts/run_demo.sh --workers 2 --output artifacts/my-demo
```

同题采样 4 条独立轨迹，检查后续 GRPO 信号：

```bash
bash scripts/run_demo.sh \
  --uid e20241028160248698752 \
  --samples 4 --workers 2 --temperature 0.7 \
  --output artifacts/my-group
```

已有运行目录不会被覆盖。CLI 检测到基础设施无效样本时以状态码 2 退出；普通策略失败仍保留在固定分母内。

## 产物与验证

每条轨迹目录保存：

| 文件 | 内容 |
| --- | --- |
| `trajectory.json` | Actor 实际消息、工具定义、每一步 observation、终局和诊断 |
| `events.jsonl` | 每步即时落盘，便于定位中断 |
| `plan.json` | 当前/最终官方格式 itinerary |
| `evaluation.json` | 私有终局评分，与 Actor observation 分离 |
| `task.private.json` | 仅评分侧使用的原题和可执行 DSL |
| `verification.json` | 重放一致性、Actor 隔离检查与上游独立复评 |

批次另有 `manifest.json`、固定分母 `summary.json` 与成功轨迹的 `sft.accepted.jsonl`。新运行还导出 `rollouts.jsonl`。报告脚本把四轨迹整理为 `grpo.groups.jsonl`。

```bash
.venv/bin/python -m pytest -q
.venv/bin/python scripts/verify_run.py artifacts/my-demo
```

`verify_run.py` 适用于已提交的完整轨迹，按原动作重建环境并用上游 `evaluate_one` 独立复评；中断轨迹保留用于故障审计，不冒充已完成行程。

本地分别生成以下目录中的实验数据后，可以重新汇总报告。

```bash
.venv/bin/python scripts/build_report.py \
  --demo artifacts/v1-hangzhou artifacts/v1-remaining artifacts/v1-shenzhen-retry \
  --group artifacts/v1-grpo-group --output artifacts/v1-report
```

## 后训练边界

- `ChinaTravelEpisodeEnv` 提供独立 `reset / step / close`，策略失败与基础设施失败分开。
- SFT 导出包含真实 messages/tools。`travel_agent.training.supervised_example` 用目标 tokenizer 的 chat template 构造 assistant-only labels；需要在选定目标模型后核对其模板。
- 四轨迹组已真实采样，当前自定义奖励均为 `[1.0, 1.0, 1.0, 1.0]`，因此当前 reward 下没有组内优势信号。2026-10-19 按官方 TPC Overall 复算后，四条路径为 `95.6429 / 96.3214 / 96.3135 / 97.0833`，已有质量差异。此前单纯归因于题目太简单不够准确，应同时检查 reward 饱和，并考虑官方偏好分与任务难度；本次未修改 reward v1。
- 远程教师采样不返回可用于本地策略更新的 rollout logprobs；后续在线 GRPO 仍需接本地策略生成器/veRL，并验证其 token mask、logprobs 和上下文边界。当前没有声称完成 GPU 训练接入。
- `.seed` 是 episode/样本标识；远程 DeepSeek 采样没有在此固定模型 RNG。已验证的可复现性是保存动作的环境重放与评分一致性。

## 数据与许可

ChinaTravel 源码遵循上游 MIT License。官方 query 和沙盒遵循 CC BY 4.0，归属 LAMDA-NeSy/ChinaTravel；来源、校验和及任务选择写在 `data/demo/manifest.json` 与 `vendor/CHINATRAVEL_SOURCE.json`。

数据来自 [官方 ChinaTravel query](https://huggingface.co/datasets/LAMDA-NeSy/ChinaTravel) 与 [官方沙盒](https://huggingface.co/datasets/LAMDA-NeSy/ChinaTravel-Sandbox)。沙盒不是实时旅游信息源。
