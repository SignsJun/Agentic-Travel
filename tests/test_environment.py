from copy import deepcopy
import json

import pytest

from travel_agent.environment import ChinaTravelEpisodeEnv
from travel_agent.tasks import load_tasks, public_task, parse_csv_task
from travel_agent.upstream import ROOT
from travel_agent.tools import TOOL_SCHEMAS


@pytest.fixture
def task():
    return load_tasks(ROOT / "data/demo/tasks.jsonl")[0]


@pytest.fixture
def env(task):
    value = ChinaTravelEpisodeEnv(max_steps=30)
    value.reset(task)
    yield value
    value.close()


def call(env, name, **arguments):
    return env.step({"name": name, "arguments": arguments})


def find(env, name, **arguments):
    result = call(env, name, **arguments)
    assert result.info["accepted"], result.observation
    return result.observation["last_action_result"]


def attraction(env):
    return find(env, "attractions_select", city="杭州", key="name", op="eq", value="灵隐寺")["rows"][0]


def test_public_task_is_whitelist_even_for_future_private_fields(task):
    task.update(secret_answer="secret-canary", seed_plan={"leak": True}, preference_py="hidden")
    public = public_task(task)
    assert "hard_logic_py" not in public
    assert "secret_answer" not in public
    assert "seed_plan" not in public
    assert "preference_py" not in public


def test_no_management_or_oracle_tools_are_exposed():
    names = {x["function"]["name"] for x in TOOL_SCHEMAS}
    assert not any(name.startswith("china_travel_") for name in names)


def test_rejected_private_tool_consumes_budget_without_mutation(env):
    result = call(env, "china_travel_load_query", oracle_translation=True)
    assert not result.info["accepted"]
    assert env.steps == 1 and env.version == 0
    assert env.draft["itinerary"] == []


def test_observation_never_contains_oracle_or_terminal_reward(env):
    text = json.dumps(env._observation({"status": "ready"}), ensure_ascii=False)
    assert "hard_logic_py" not in text and "reward_version" not in text
    assert "total_cost=0" not in text


def test_meal_coverage_lists_missing_meals_without_extra_actions(env):
    before = env.steps
    coverage = env._observation({})["draft_summary"]["meal_coverage"]
    assert coverage == [{"day": 1, "counts": {"breakfast": 0, "lunch": 0, "dinner": 0},
                         "missing": ["breakfast", "lunch", "dinner"], "duplicates": [], "complete": False}]
    assert env.steps == before


def test_meal_coverage_distinguishes_three_meal_types_and_duplicates(env):
    def meal(kind):
        return {"type": kind, "position": "test", "start_time": "12:00", "end_time": "13:00",
                "cost": 10, "transports": []}
    env.draft["itinerary"] = [{"day": 1, "activities": [meal("breakfast"), meal("lunch"), meal("dinner")]}]
    result = env._observation({})["draft_summary"]["meal_coverage"][0]
    assert result["complete"] and not result["missing"]
    env.draft["itinerary"][0]["activities"] = [meal("lunch"), meal("lunch"), meal("lunch")]
    result = env._observation({})["draft_summary"]["meal_coverage"][0]
    assert not result["complete"]
    assert result["missing"] == ["breakfast", "dinner"] and result["duplicates"] == ["lunch"]


def test_meal_coverage_includes_unfilled_days(env):
    env.public_task["days"] = 2
    result = env._observation({})["draft_summary"]["meal_coverage"]
    assert [day["day"] for day in result] == [1, 2]
    assert all(len(day["missing"]) == 3 for day in result)


def test_official_check_pass_does_not_hide_unmet_planning_targets(env, monkeypatch):
    # Regression: an actual officially valid rollout had one sight and no breakfast.
    monkeypatch.setattr("travel_agent.environment.public_checks", lambda *args: {"commonsense_pass": True})
    def item(kind, name):
        return {"type": kind, "position": name, "start_time": "12:00", "end_time": "13:00",
                "cost": 0, "transports": []}
    env.public_task["days"] = 2
    env.draft["itinerary"] = [{"day": 1, "activities": [item("attraction", "a"),
        item("attraction", "a"), item("lunch", "b"), item("dinner", "c")]}]
    result = call(env, "check_draft")
    check = result.observation["last_action_result"]
    assert check["commonsense_pass"]  # Default targets never rewrite the official result.
    review = check["planning_review"]
    assert not review["default_targets_met"]
    assert review["days"][0]["distinct_attractions"] == 1  # Repetition cannot meet the minimum.
    assert review["days"][0]["missing_meals"] == ["breakfast"]
    assert review["days"][1]["distinct_attractions"] == 0  # Unfilled days also need review.
    assert not result.observation["public_check"]["default_targets_met"]
    assert env.version == 0 and not result.done


def test_default_planning_targets_allow_two_distinct_sights_and_three_meals(env):
    def item(kind, name):
        return {"type": kind, "position": name, "start_time": "12:00", "end_time": "13:00",
                "cost": 0, "transports": []}
    env.draft["itinerary"] = [{"day": 1, "activities": [
        item("attraction", "a"), item("attraction", "b"), item("breakfast", "c"),
        item("lunch", "d"), item("dinner", "e")]}]
    review = env._planning_review()
    assert review["default_targets_met"]  # Four is preferred, not a new validity gate.
    assert not review["preferred_target_met"]
    assert review["days"][0]["sightseeing_target_shortfall"] == 2
    env.draft["itinerary"][0]["activities"].extend([item("attraction", "f"), item("attraction", "g")])
    assert env._planning_review()["preferred_target_met"]


def test_pagination_is_tied_to_result_and_episode(env, task):
    first = find(env, "attractions_select", city="杭州", key="price", op="ge", value=0)
    find(env, "restaurants_select", city="杭州", key="price", op="le", value=100)
    page2 = find(env, "next_page", result_id=first["result_id"])
    assert page2["tool"] == "attractions_select" and page2["page"] == 2
    other = ChinaTravelEpisodeEnv()
    other.reset(task)
    try:
        rejected = call(other, "next_page", result_id=first["result_id"])
        assert not rejected.info["accepted"]
        assert other.entities == {}
    finally:
        other.close()


def test_refs_survive_later_queries_and_prices_are_grounded(env):
    row = attraction(env)
    find(env, "restaurants_select", city="杭州", key="price", op="le", value=80)
    result = call(env, "upsert_day", day=1, activities=[{
        "type": "attraction", "entity_ref": row["entity_ref"], "start_time": "10:00", "end_time": "11:00"}])
    assert result.info["accepted"]
    item = env.draft["itinerary"][0]["activities"][0]
    assert item["position"] == row["name"]
    assert item["price"] == row["price"] and item["cost"] == item["price"] * item["tickets"]


def test_day_replacement_is_atomic_on_bad_reference(env):
    row = attraction(env)
    args = {"day": 1, "activities": [{"type": "attraction", "entity_ref": row["entity_ref"],
                                      "start_time": "10:00", "end_time": "11:00"}]}
    assert call(env, "upsert_day", **args).info["accepted"]
    before, version = deepcopy(env.draft), env.version
    args["activities"].append({"type": "lunch", "entity_ref": "invented", "start_time": "12:00", "end_time": "13:00"})
    assert not call(env, "upsert_day", **args).info["accepted"]
    assert env.version == version and env.draft == before


def test_routes_come_from_worldenv_and_keep_individual_and_total_cost(env):
    inbound = find(env, "intercity_transport_select", start_city="上海", end_city="杭州",
                   intercity_type="train", earliest_leave_time="07:00")["rows"][0]
    row = attraction(env)
    result = call(env, "upsert_day", day=1, activities=[
        {"type": "train", "entity_ref": inbound["entity_ref"]},
        {"type": "attraction", "entity_ref": row["entity_ref"], "start_time": "10:00", "end_time": "11:00",
         "transport_mode": "metro", "departure_time": inbound["EndTime"]},
    ])
    assert result.info["accepted"]
    item = env.draft["itinerary"][0]["activities"][1]
    expected = env.world.transportation.goto("杭州", inbound["To"], row["name"], inbound["EndTime"], "metro")
    assert len(item["transports"]) == len(expected)
    for actual, native in zip(item["transports"], expected, strict=True):
        assert actual["start_time"] == native["start_time"] and actual["end_time"] == native["end_time"]
        assert actual["price"] == native["cost"]


def test_submit_checks_version_and_terminal_reward_stays_private(env):
    row = attraction(env)
    call(env, "upsert_day", day=1, activities=[{
        "type": "attraction", "entity_ref": row["entity_ref"], "start_time": "10:00", "end_time": "11:00"}])
    stale = call(env, "submit_plan", draft_version=env.version + 1)
    assert not stale.info["accepted"] and not stale.done
    result = call(env, "submit_plan", draft_version=env.version)
    assert result.terminated and result.info["evaluation"]["schema_pass"]
    assert not result.info["evaluation"]["all_pass"]  # Required round-trip transport is absent.
    assert "evaluation" not in result.observation and "reward" not in result.observation
    with pytest.raises(RuntimeError, match="terminal"):
        call(env, "get_draft")


def test_max_steps_also_limits_rejected_actions(task):
    value = ChinaTravelEpisodeEnv(max_steps=2)
    value.reset(task)
    try:
        call(value, "not_a_tool")
        result = call(value, "not_a_tool")
        assert result.truncated and result.info["termination_reason"] == "max_steps"
        assert result.reward < 0 and not result.info["infrastructure_invalid"]
    finally:
        value.close()


def test_check_is_public_and_stale_after_edit(env):
    row = attraction(env)
    activities = [{"type": "attraction", "entity_ref": row["entity_ref"], "start_time": "10:00", "end_time": "11:00"}]
    call(env, "upsert_day", day=1, activities=activities)
    result = call(env, "check_draft")
    assert result.observation["public_check"]["current"]
    assert "logical_fraction" not in result.model_text() and "logic_py_" not in result.model_text()
    activities[0]["end_time"] = "11:30"
    result = call(env, "upsert_day", day=1, activities=activities)
    assert not result.observation["public_check"]["current"]


def test_csv_normalization_decodes_lines_without_altering_constraint():
    row = {"uid": "x", "days": "1", "people_number": "2", "limit_rooms": "False",
           "hard_logic_py": "['total=0\\nresult=(total==0)']"}
    parsed = parse_csv_task(row)
    assert parsed["hard_logic_py"] == ["total=0\nresult=(total==0)"]
    assert parsed["people_number"] == 2


def test_evaluator_failure_is_infrastructure_invalid_not_policy_rejection(env, monkeypatch):
    row = attraction(env)
    call(env, "upsert_day", day=1, activities=[{
        "type": "attraction", "entity_ref": row["entity_ref"], "start_time": "10:00", "end_time": "11:00"}])
    def broken(*args):
        raise ValueError("bad evaluator data")
    monkeypatch.setattr("travel_agent.environment.evaluate_terminal", broken)
    result = call(env, "submit_plan", draft_version=env.version)
    assert result.truncated and result.info["infrastructure_invalid"]
    assert result.info["termination_reason"] == "environment_error"


def test_replacing_previous_day_rebuilds_next_days_route(task):
    task = deepcopy(task)
    task["days"] = 2
    value = ChinaTravelEpisodeEnv()
    value.reset(task)
    try:
        hotels = find(value, "accommodations_select", city="杭州", key="price", op="le", value=1000)["rows"]
        dest = attraction(value)
        hotel_day = lambda row: [{"type": "accommodation", "entity_ref": row["entity_ref"],
                                 "start_time": "21:00", "end_time": "23:00"}]
        call(value, "upsert_day", day=1, activities=hotel_day(hotels[0]))
        call(value, "upsert_day", day=2, activities=[{"type": "attraction", "entity_ref": dest["entity_ref"],
             "start_time": "10:00", "end_time": "11:00", "transport_mode": "taxi", "departure_time": "09:00"}])
        assert value.draft["itinerary"][1]["activities"][0]["transports"][0]["start"] == hotels[0]["name"]
        result = call(value, "upsert_day", day=1, activities=hotel_day(hotels[1]))
        assert result.info["accepted"]
        assert value.draft["itinerary"][1]["activities"][0]["transports"][0]["start"] == hotels[1]["name"]
    finally:
        value.close()
