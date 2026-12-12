"""One tool schema shared by all inference and training entrypoints."""

from copy import deepcopy
from travel_agent import upstream
from agent_env.tools import TOOL_SPECS

EXCLUDED = {"china_travel_world_command", "china_travel_list_splits", "china_travel_load_query", "next_page"}
QUERY_TOOLS = {name: spec for name, spec in TOOL_SPECS.items() if name not in EXCLUDED}


def tool(name, description, properties=None, required=None):
    return {"type": "function", "function": {"name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {},
                       "required": required or [], "additionalProperties": False}}}


TIME = {"type": "string", "pattern": r"^\d{2}:\d{2}$"}
ACTIVITY = {
    "type": "object", "additionalProperties": False,
    "required": ["type", "entity_ref"],
    "properties": {
        "type": {"type": "string", "enum": ["train", "airplane", "attraction", "breakfast", "lunch", "dinner", "accommodation"]},
        "entity_ref": {"type": "string", "description": "必须是本 episode 查询结果已经展示的 entity_ref"},
        "start_time": TIME, "end_time": TIME,
        "transport_mode": {"type": "string", "enum": ["walk", "metro", "taxi"], "description": "从上个活动地点到本活动地点；环境调用 WorldEnv.goto 计算真实路线"},
        "departure_time": TIME,
        "tickets": {"type": "integer", "minimum": 1},
        "rooms": {"type": "integer", "minimum": 1},
        "cars": {"type": "integer", "minimum": 1},
    },
}


def schemas():
    result = [deepcopy(spec.to_openai_tool()) for spec in QUERY_TOOLS.values()]
    result.extend([
        tool("next_page", "按 result_id 获取已查询结果的下一页。不同查询的分页互不影响。",
             {"result_id": {"type": "string"}}, ["result_id"]),
        tool("upsert_day", "创建或替换一天的草稿。按时间顺序传入紧凑活动；保留已查 entity_ref。城际交通时间/价格从所选班次填入；其他活动必须传 start_time/end_time。不同地点间必须选择 transport_mode，可显式指定 departure_time。环境只计算真实字段，不替你选择行程。替换早期天数后会重算后续交通。",
             {"day": {"type": "integer", "minimum": 1}, "activities": {"type": "array", "minItems": 1, "maxItems": 20, "items": ACTIVITY}}, ["day", "activities"]),
        tool("get_draft", "读取完整官方格式草稿，或读取一天的紧凑草稿；空参数读取全部。",
             {"day": {"type": "integer", "minimum": 1}}),
        tool("check_draft", "检查公开沙盒事实、时间空间衔接、用餐和字段。planning_review 另列逐天缺餐、重复餐次、景点数量及距离4个景点目标的差额；最低2个与尽量4个分开报告，允许明确用户例外，与官方 commonsense_pass 分开。不返回隐藏任务 DSL 或通过率。"),
        tool("submit_plan", "终止动作：提交环境当前草稿并结算。提交前查看 meal_coverage 和 check_draft.planning_review，确认每天三餐各一次、普通观光日至少2个不同景点且尽量4个（明确偏好或可行性例外须说明），往返交通、每天行程、住宿完整且公开检查通过，节奏符合用户需求。失败提交也终止。",
             {"draft_version": {"type": "integer", "minimum": 1}}, ["draft_version"]),
    ])
    return result


TOOL_SCHEMAS = schemas()
SCHEMA_BY_NAME = {x["function"]["name"]: x["function"]["parameters"] for x in TOOL_SCHEMAS}
TOOL_SCHEMA_VERSION = "travel-tools-v1.3"
