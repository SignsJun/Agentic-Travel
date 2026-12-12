import asyncio
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from travel_agent.live.environment import LiveTravelEnv
from travel_agent.live.places import daily_opening_matches

TASK = {"uid": "places", "start_city": "南京", "target_city": "成都", "departure_date": "2026-10-24",
        "days": 3, "people_number": 2, "nature_language": "真实吃住"}


class Broker:
    status = {"amap": {"status": "connected"}}
    config = {"servers": {"amap": {}}}
    tools = {"detail": {"server": "amap", "remote_name": "maps_search_detail"},
             "search": {"server": "amap", "remote_name": "maps_text_search"}}

    def schemas(self):
        return []


def env():
    return LiveTravelEnv(Broker(), TASK, clock=lambda: datetime(2026, 10, 21, 16, tzinfo=ZoneInfo("Asia/Shanghai")))


def register(e, tool, data, args=None):
    return e._register({"status": "ok", "server": "amap", "tool": tool, "arguments": args or {}, "data": data,
                        "query_id": "test", "observed_at": "2026-10-21T16:00:00+08:00"})


def test_real_detail_object_is_registered_and_details_require_an_observed_id():
    e = env()
    with pytest.raises(ValueError, match="actually returned"):
        e._guard_query("detail", {"id": "unknown"})
    search = register(e, "maps_text_search", {"pois": [{"id": "restaurant", "name": "餐厅", "typecode": "050100"}]})[0]
    assert search["poi_category"] == "restaurant" and not search["detail_observed"]
    assert e._guard_query("detail", {"id": "restaurant"}) == {"id": "restaurant"}
    detail = register(e, "maps_search_detail", {"id": "restaurant", "name": "餐厅真实名称", "type": "餐饮服务;中餐厅",
                      "address": "真实地址", "location": "104.05,30.66"}, {"id": "restaurant"})[0]
    assert detail["detail_observed"] and detail["data"]["address"] == "真实地址"
    assert register(e, "maps_search_detail", {"id": "wrong", "name": "错误地点"}, {"id": "restaurant"}) == []
    with pytest.raises(ValueError, match="destination"):
        e._guard_query("search", {"keywords": "餐厅", "city": "北京"})


def test_meals_use_restaurants_and_observed_daily_hours_without_fabricating_weekday_hours():
    e = env()
    hotel = register(e, "maps_text_search", {"pois": [{"id": "hotel", "name": "酒店", "typecode": "100100"}]})[0]
    meal = {"day": 2, "summary": "午餐", "rail_legs": [], "activities": [
        {"name": "自定名称", "start_time": "12:00", "end_time": "13:00", "activity_type": "lunch", "place_ref": hotel["entity_ref"]}]}
    with pytest.raises(ValueError, match="restaurant POI"):
        e._day(meal)
    search_only = register(e, "maps_text_search", {"pois": [{"id": "search-r", "name": "餐厅", "typecode": "050100"}]})[0]
    meal["activities"][0]["place_ref"] = search_only["entity_ref"]
    with pytest.raises(ValueError, match="Read restaurant details"):
        e._day(meal)
    detail = {"id": "r", "name": "真实餐厅", "type": "餐饮服务", "open_time": "11:00-21:30", "opentime2": "周一至周日 11:00-21:30"}
    restaurant = register(e, "maps_search_detail", detail, {"id": "r"})[0]
    meal["activities"][0]["place_ref"] = restaurant["entity_ref"]
    assert e._day(meal)["activities"][0]["name"] == "真实餐厅"
    wrong_time = deepcopy(meal)
    wrong_time["activities"][0].update(start_time="07:00", end_time="08:00")
    with pytest.raises(ValueError, match="opening hours"):
        e._day(wrong_time)
    assert daily_opening_matches({**detail, "opentime2": "周一 11:00-21:30"}, "12:00", "13:00") is None


def test_lodging_place_is_not_a_room_quote_and_dates_are_guarded():
    e = env()
    detail = register(e, "maps_search_detail", {"id": "h", "name": "真实酒店", "type": "住宿服务;宾馆酒店"}, {"id": "h"})[0]
    args = {"place_ref": detail["entity_ref"], "checkin": "2026-10-24", "checkout": "2026-10-26"}
    _, info = asyncio.run(e.step({"name": "live_select_lodging", "arguments": args}))
    assert info["accepted"] and e.draft["lodging_places"][0]["reservation_status"] == "not_booked"
    assert e.draft["stays"] == [] and not e.check()["hotel_quotes_are_production"]
    _, info = asyncio.run(e.step({"name": "live_select_stay", "arguments": {"offer_ref": detail["entity_ref"]}}))
    assert not info["accepted"]
    _, info = asyncio.run(e.step({"name": "live_select_lodging", "arguments": {**args, "checkout": "2026-10-27"}}))
    assert not info["accepted"] and len(e.lodging_places) == 1


def test_studio_requires_place_details_but_allows_suggested_transfers():
    e = LiveTravelEnv(Broker(), TASK, require_places=True)
    activity = dict(name="午饭", activity_type="lunch", start_time="11:30", end_time="12:20")
    day = dict(day=1, summary="抵达", activities=[activity], rail_legs=[])
    with pytest.raises(ValueError, match="maps_search_detail"):
        e._day(day)
    activity.update(activity_type="transfer", name="从车站到酒店")
    assert e._day(day)["activities"][0]["verification"] == "suggestion_pending_mcp"
    e.days[1] = e._day(day)
    assert any("maps_search_detail" in error for error in e.check()["errors"])
    assert env()._day(day)["activities"][0]["name"] == "从车站到酒店"
