# Git 与实验记录

## 公开发布

GitHub 仓库使用 `release/studio` 作为默认分支。首次发布只包含审核过的源码快照。下文的开发分支、提交号与实验标签属于原始本地仓库，部分旧提交曾包含生成结果。

在原始开发仓库更新公开版时，先检查文件清单、凭据和测试。以公开分支的上一次提交为父提交发布新的源码快照，避免将本地实验历史、标签、个人邮箱或生成结果一起推送。新克隆的仓库可直接从公开分支创建功能分支。

## 本地开发历史

本地仓库于 2026-10-20 初始化。`main` 保存现有 harness 基线，标签 `harness-v2.3-baseline`；3/4/5 天实验在 `exp/long-horizon-3-5-days` 分支开展。

- 代码、测试、脚本、报告模板、固定任务输入和开发文档进入 Git。
- 生成的网页、评分汇总、实验报告、截图与轨迹放在 `reports/` 或 `artifacts/`，仅保留本地，两个目录均已加入忽略规则。
- `.env`、虚拟环境、原始下载和沙盒数据库不提交；原始轨迹保留本机，用下载校验和、任务 ID、交互契约散列和运行目录定位。
- 固定任务及运行代码先提交，再调用模型。每个批次和轨迹记录启动时的 Git commit、分支、工作区是否有修改，以及步数与字符预算。
- 新版结果不覆盖旧尝试；报告区分提交、通过、未完成与基础设施错误。失败样本保留在实际分母。
- 网页只包含公开任务、行程、动作摘要和评分汇总，不包含凭据或可执行隐藏约束。

重跑实验：

```bash
.venv/bin/python scripts/prepare_horizon_tasks.py
.venv/bin/python -m travel_agent.cli --tasks data/horizon/tasks.jsonl \
  --workers 3 --max-steps 60 --output artifacts/horizon-new-run
```

初始试跑使用每题 1 条轨迹、同一模型/Prompt、60 步和 280000 字符预算。原题主题与约束不同，不能把差异只归因于行程天数。保存动作的重放可复现；远程模型采样没有固定模型 RNG。

本轮基线启动 commit 为 `4a6afe7`；4 天在首个动作前遇到服务连接故障，以 `f1921ed` 单独重试。两个启动工作区均干净；后者仅增加报告工具与公开快照，Actor 交互契约 SHA256 相同。3 天 97.22、4 天 98.23、5 天 20.00 分，全部保存动作重放且官方复评一致；5 天任务逻辑未通过，未因评分较低重采样。

重新生成并查看网页：

```bash
.venv/bin/python scripts/prepare_report_map.py
.venv/bin/python scripts/build_horizon_report.py \
  --runs artifacts/horizon-2026-10-20/baseline artifacts/horizon-2026-10-20/retry-4d
.venv/bin/python -m http.server 8787 --bind 127.0.0.1 --directory reports
```

打开 `http://127.0.0.1:8787/long-horizon-2026-10-20/index.html`。网页本身是独立 HTML，底图与脚本内嵌，可离线查看。地图准备脚本首次下载成都局部 OSM 矢量数据，后续复用 `artifacts/maps/` 缓存；报告生成器本身不联网。地图的数据来源、展示规则与边界见[地图展示说明](report-presentation.md)。这些链接依赖本地运行产物，新检出的代码需要先运行实验再生成报告。公开报告的人工复评解读在同目录 `findings.json`，生成器将其与真实指标分开保存。

当前使用本地提交管理，未配置远端或执行推送。此前提交过的生成结果已在后续提交中取消跟踪，本地文件保留；既有提交历史未重写。
