# 行程地图与成果展示

在现有 3 / 4 / 5 天报告中加入可交互路线地图，让用户看清每天去哪里、按什么顺序走、是否存在折返，再查看原有评分与动作记录。

- **地图与每日行程联动**：切换规划和 D1–D5，地图、编号列表与当天摘要一起变化；“全部”用稳定的每日颜色叠加全程路线。
- **编号与箭头**：直接使用保存的活动顺序。实心标记表示景点，空心表示餐饮、酒店与车站；近邻站点合并编号，列表仍保留每个活动。连续编号显示为范围，酒店出发与返回可显示 `1·8`。
- **局部查看**：点击地图或列表，显示时间、交通方式与保存的费用；“查看地点周边”、缩放、鼠标拖动与“适合路线”帮助检查局部安排。手机采用上下布局。
- **跨天与跨城**：需要时补上前一晚酒店作为当天出发点；南京往返班次单独展示，成都地图只标成都站点，避免远程线路压缩市内细节。跨午夜只展示原始钟点并提示，未推断到达日期。

展示从保存的行程派生，不修改模型动作、行程或评分。`report_map.py` 从 WorldEnv 的 POI 数据读取经纬度，输出 GeoJSON 的经度、纬度顺序。缺少或无效坐标的活动保留在列表中，相邻连线断开，避免补造地点或跨过未知地点连线。交通距离、方式和费用取保存的运输段；这些是沙盒数据，未当作道路导航重新计算。

`prepare_report_map.py` 从 [Overpass API](https://dev.overpass-api.de/overpass-doc/en/preface/commons.html) 一次性查询成都局部道路、河流、公园与区域名称，保存查询散列、时间和来源。缓存默认覆盖纬度 30.53–30.82、经度 103.94–104.21，可用 `--bbox south,west,north,east` 指定其他范围。底图使用 [OpenStreetMap 数据及 ODbL 许可](https://www.openstreetmap.org/copyright)，页面保留可见署名。上游 POI 未声明坐标系，因此使用原值并在地图下说明可能偏移，没有静默做坐标转换。

`build_horizon_report.py` 将缓存的 GeoJSON、`itinerary-map.css` 与 `itinerary-map.js` 嵌入单个 HTML。浏览器使用 Mercator 投影绘制底图，不依赖外部瓦片、地图 SDK、API key 或运行时网络。缺少底图缓存时明确提示，仍可查看坐标落点和活动列表。

```bash
.venv/bin/python scripts/prepare_report_map.py
.venv/bin/python scripts/build_horizon_report.py \
  --runs artifacts/horizon-2026-10-20/baseline artifacts/horizon-2026-10-20/retry-4d
.venv/bin/python -m http.server 8787 --bind 127.0.0.1 --directory reports
```

默认打开 `http://127.0.0.1:8787/long-horizon-2026-10-20/index.html#route-explorer`。切换其他底图缓存用 `--map-data`，主动更新地图缓存用准备脚本的 `--refresh`。

单元测试覆盖坐标顺序、缺失坐标断线、前晚酒店、进出城站点、多段地铁交通与原始计划不变。网页检查覆盖全部 12 天、全程叠加、站点详情、局部缩放和桌面 / 手机布局。Git 仅提交生成代码、模板、测试和说明；底图缓存、网页、截图与运行结果继续留在忽略目录。
