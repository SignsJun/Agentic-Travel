本目录仅包含开发演示题：官方 easy 集前两题（杭州、深圳各一天）及第一道两天题（上海）。

题目来自 [LAMDA-NeSy/ChinaTravel](https://huggingface.co/datasets/LAMDA-NeSy/ChinaTravel)，遵循 CC BY 4.0。
使用 `scripts/bootstrap_data.py` 从带校验的官方 CSV 重建，DSL 仅解析列表并将文本换行转为实际换行，不修改约束。

`hard_logic_py` 是评分侧私有标注。Actor 的输入仅由 `public_task()` 白名单生成。
该集合用于开发调试，不代表留出测试结果，也不应作为未来正式评估集。
