import asyncio
from copy import deepcopy
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from travel_agent.live.environment import LiveTravelEnv
from travel_agent.live.runner import continuation_context, restore_recorded_state
import pytest

NOW = datetime(2026, 10, 21, 12, tzinfo=ZoneInfo("Asia/Shanghai"))
TASK = {"uid": "live-test", "start_city": "南京", "target_city": "成都", "departure_date": "2026-10-24", "days": 3,
        "people_number": 2, "nature_language": "test"}


class FakeMCP:
    def __init__(self):
        self.status = {"rail": {"status": "connected"}, "amap": {"status": "not_configured"}}
        self.config = {"servers": {"rail": {"date_fields": {"get-tickets": "date"}}}}
        self.tools = {"mcp_rail_get_tickets": {"server": "rail", "remote_name": "get-tickets"}}
        self.calls = []

    def schemas(self):
        return [{"type": "function", "function": {"name": "mcp_rail_get_tickets", "parameters": {
            "type": "object", "properties": {"date": {"type": "string"}, "fromStation": {"type": "string"},
                                               "toStation": {"type": "string"}, "limitedNum": {"type": "integer"}},
            "required": ["date", "fromStation", "toStation"]}}}]

    async def call(self, name, arguments):
        self.calls.append((name, arguments))
        return {"status": "ok", "server": "rail", "tool": "get-tickets", "arguments": arguments,
                "observed_at": NOW.isoformat(), "source_url": "https://example.test", "data": [{
                    "start_date": arguments["date"], "arrive_date": arguments["date"], "start_train_code": "G1",
                    "start_time": "08:00", "arrive_time": "17:00", "prices": [{"seat_name": "二等座", "price": 900, "num": "有"}]}]}


def query(env, origin="南京", target="成都", date="2026-10-24"):
    return asyncio.run(env.step({"name": "mcp_rail_get_tickets", "arguments": {"date": date, "fromStation": origin, "toStation": target, "limitedNum": 99}}))


def test_date_presale_and_route_guards_reject_without_network_or_substitution():
    mcp = FakeMCP()
    env = LiveTravelEnv(mcp, TASK, clock=lambda: NOW)
    for date, origin in [("2026-10-25", "上海"), ("2026-10-22", "南京")]:
        observation, info = query(env, origin=origin, date=date)
        assert not info["accepted"] and observation["last_action_result"]["status"] == "action_rejected"
    future = LiveTravelEnv(mcp, {**TASK, "departure_date": "2026-12-01"}, clock=lambda: NOW)
    observation, info = query(future, date="2026-12-01")
    assert not info["accepted"] and "not sold out" in observation["last_action_result"]["error"]
    assert not mcp.calls


def test_reference_dates_atomic_edits_suggestions_and_stale_evidence():
    mcp = FakeMCP()
    env = LiveTravelEnv(mcp, TASK, clock=lambda: NOW)
    query(env)
    assert mcp.calls[0][1]["limitedNum"] == 8
    query(env, "成都", "南京", "2026-10-26")
    for day, ref in [(1, "live-e0001"), (3, "live-e0002")]:
        observation, info = asyncio.run(env.step({"name": "live_upsert_day", "arguments": {
            "day": day, "summary": "proposal", "rail_legs": [{"entity_ref": ref, "seat_name": "二等座"}], "activities": []}}))
        assert info["accepted"]
    observation, info = asyncio.run(env.step({"name": "live_upsert_day", "arguments": {
        "day": 2, "summary": "proposal", "rail_legs": [], "activities": [{"name": "武侯祠", "start_time": "10:00", "end_time": "12:00"}]}}))
    assert info["accepted"] and env.days[2]["activities"][0]["verification"] == "suggestion_pending_mcp"
    assert env.check()["rail_and_date_checks_pass"] and not env.check()["local_poi_evidence_complete"]
    old = deepcopy(env.draft)
    _, info = asyncio.run(env.step({"name": "live_upsert_day", "arguments": {
        "day": 2, "summary": "bad", "rail_legs": [{"entity_ref": "live-e0001", "seat_name": "二等座"}], "activities": []}}))
    assert not info["accepted"] and env.draft == old
    env.clock = lambda: NOW + timedelta(hours=1)
    assert any("Stale" in e for e in env.check()["errors"])
    _, info = asyncio.run(env.step({"name": "live_submit_plan", "arguments": {"draft_version": env.version}}))
    assert not info["accepted"] and not env.done


def test_sold_out_and_provider_failure_are_not_successful_train_evidence():
    mcp = FakeMCP()
    env = LiveTravelEnv(mcp, TASK, clock=lambda: NOW)
    query(env)
    env.evidence["live-e0001"]["data"]["prices"][0]["num"] = "无"
    _, info = asyncio.run(env.step({"name": "live_upsert_day", "arguments": {
        "day": 1, "summary": "bad", "rail_legs": [{"entity_ref": "live-e0001", "seat_name": "二等座"}], "activities": []}}))
    assert not info["accepted"] and env.version == 0
    async def failed(name, args):
        return {"status": "provider_error", "server": "rail", "tool": "get-tickets", "arguments": args, "data": "Error: failed"}
    mcp.call = failed
    observation, info = query(env)
    assert not info["accepted"] and observation["last_action_result"]["status"] == "provider_error"
    assert len(env.evidence) == 1


def test_overnight_train_and_destination_window_check_uses_full_dates():
    env = LiveTravelEnv(FakeMCP(), TASK, clock=lambda: NOW)
    query(env)
    query(env, "成都", "南京", "2026-10-26")
    env.evidence["live-e0001"]["data"].update(arrive_date="2026-10-25", arrive_time="09:00")
    for day, legs, activities in [(1, [{"entity_ref": "live-e0001", "seat_name": "二等座"}], []),
                                   (2, [], [{"name": "Too early after overnight train", "start_time": "08:00", "end_time": "10:00"}]),
                                   (3, [{"entity_ref": "live-e0002", "seat_name": "二等座"}], [])]:
        _, info = asyncio.run(env.step({"name": "live_upsert_day", "arguments": {"day": day, "summary": "test", "rail_legs": legs, "activities": activities}}))
        assert info["accepted"]
    errors = env.check()["errors"]
    assert any("overnight" in e for e in errors) and any("arrival/return window" in e for e in errors)


def test_continuation_preserves_receipts_refs_and_expiry_without_overwriting_parent():
    source = LiveTravelEnv(FakeMCP(), TASK, clock=lambda: NOW)
    query(source)
    asyncio.run(source.step({"name": "live_upsert_day", "arguments": {
        "day": 1, "summary": "test", "rail_legs": [{"entity_ref": "live-e0001", "seat_name": "二等座"}], "activities": []}}))
    parent = {"backend": "live", "training_eligible": False, "task": source.task, "plan": source.draft}
    original = deepcopy(parent)
    resumed = LiveTravelEnv(FakeMCP(), TASK, clock=lambda: NOW + timedelta(hours=1))
    restore_recorded_state(resumed, parent, source.receipts)
    assert resumed.draft == source.draft and resumed.receipts == source.receipts
    assert resumed.version == source.version and not resumed.done
    assert any("Stale train evidence" in error for error in resumed.check()["errors"])
    context = continuation_context(resumed)
    assert context["draft"]["itinerary"][0]["rail_legs"][0]["entity_ref"] == "live-e0001"
    assert any("Stale train evidence" in error for error in context["checks"]["errors"])
    assert "task" not in context["draft"]
    assert context["fresh_quote_entities"] == []
    fresh = LiveTravelEnv(FakeMCP(), TASK, clock=lambda: NOW)
    restore_recorded_state(fresh, parent, source.receipts)
    assert continuation_context(fresh)["fresh_quote_entities"][0]["entity_ref"] == "live-e0001"
    resumed.days[1]["summary"] = "changed"
    assert parent == original
    with pytest.raises(ValueError, match="Only recorded live"):
        restore_recorded_state(resumed, {**parent, "training_eligible": True}, source.receipts)
    broken = deepcopy(parent)
    broken["plan"]["itinerary"][0]["rail_legs"][0]["entity_ref"] = "missing"
    with pytest.raises(ValueError, match="missing live evidence"):
        restore_recorded_state(LiveTravelEnv(FakeMCP(), TASK, clock=lambda: NOW), broken, source.receipts)
