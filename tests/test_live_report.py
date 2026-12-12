from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_live_report import driving_references, render
import json
import pytest
from build_report import read_runs
from score_saved_plans import read_record


def test_unverified_local_activity_stays_labeled_and_html_is_escaped():
    trace = {"task": {"start_city": '<img src=x onerror="alert(1)">', "target_city": "成都", "departure_date": "2026-10-24",
                      "return_date": "2026-10-26", "days": 3, "people_number": 2},
             "providers": {"rail": {"status": "connected"}, "amap": {"status": "not_configured"}},
             "status": "proposal_submitted", "created_at": "2026-10-21", "plan": {"itinerary": [{"day": 2,
                "date": "2026-10-25", "summary": "</script>", "rail_legs": [], "activities": [{
                    "name": "武侯祠", "start_time": "10:00", "end_time": "12:00"}]}]}, "live_checks": {}, "steps": [], "git": {}}
    html = render(trace, [])
    assert '<img src=x onerror="alert(1)">' not in html
    assert '&lt;img src=x onerror=&quot;alert(1)&quot;&gt;' in html
    assert "地点与接驳待确认" in html
    assert "住宿待选择" in html and "尚未预订" in html
    assert "reward = null" not in html and "未配置 Key" not in html
    assert "observation" not in html and "模型怎样" not in html


def test_traveler_cost_is_only_the_recorded_ticket_subtotal():
    task = {"start_city": "南京", "target_city": "成都", "departure_date": "2026-10-24",
            "return_date": "2026-10-26", "days": 3, "people_number": 2}
    def leg(price, start, end):
        return {"data": {"start_date": "2026-10-24", "arrive_date": "2026-10-24", "start_time": "07:41",
                         "arrive_time": "17:53", "from_station": start, "to_station": end, "start_train_code": "G1887"},
                "seat": {"price": price, "seat_name": "二等座", "num": "有"}, "quoted_total": price * 2,
                "observed_at": "2026-10-21T11:55:56+08:00"}
    trace = {"task": task, "status": "proposal_submitted", "plan": {"itinerary": [
        {"day": 1, "date": "2026-10-24", "rail_legs": [leg(924, "南京南", "成都东"), leg(851, "成都东", "南京南")], "activities": []}]},
             "live_checks": {"rail_and_date_checks_pass": True}}
    html = render(trace, [])
    assert "3,550" in html and "1,775" in html
    assert "这不是整趟旅行总价" in html
    assert "10-21 11:55（北京时间）" in html
    assert "车票价格和余票以重新查询为准" in html
    assert "Git <code>" not in html and "training_eligible" not in html


def test_real_food_details_and_test_room_prices_remain_distinct():
    task = {"start_city": "南京", "target_city": "成都", "departure_date": "2026-10-24", "return_date": "2026-10-26",
            "days": 3, "people_number": 2, "hotel_occupancies": [{"adults": 2}]}
    evidence = {"data": {"id": "restaurant", "name": "真实餐厅", "address": "门店地址<script>", "location": "104.05,30.66",
                         "type": "餐饮服务", "opentime2": "周一至周日 11:00-21:30", "cost": "59.00"},
                "observed_at": "2026-10-21T16:00:00+08:00", "detail_observed": True}
    hotel = {"data": {"id": "hotel", "name": "真实酒店地点", "address": "酒店地址", "location": "104.06,30.67",
                      "type": "住宿服务", "cost": "999.00"}, "checkin": "2026-10-24", "checkout": "2026-10-26",
             "observed_at": "2026-10-21T16:00:00+08:00"}
    trace = {"task": task, "status": "proposal_submitted", "plan": {"itinerary": [
        {"day": 2, "date": "2026-10-25", "rail_legs": [], "activities": [{"name": "真实餐厅", "start_time": "12:00", "end_time": "13:00",
            "activity_type": "lunch", "place_ref": "r", "evidence": evidence}]}], "lodging_places": [hotel], "stays": [
                {"data": {"hotel_name": "供应商测试酒店", "checkin": "2026-10-24", "checkout": "2026-10-26", "currency": "CNY",
                          "total_for_stay": 8000, "data_environment": "provider_test", "rooms": [{"name": "测试房型"}]},
                 "observed_at": "2026-10-21T16:00:00+08:00"}]}, "live_checks": {}}
    html = render(trace, [])
    assert 'class="restaurant-card"' in html and "周一至周日 11:00-21:30" in html and "¥59" in html
    assert '门店地址&lt;script&gt;' in html and '门店地址<script>' not in html
    assert "https://uri.amap.com/marker?" in html
    assert "1间房 · 2位成人" in html and "测试房型" in html
    assert "整段住宿测试金额" in html and "不计入实际住宿预算" in html
    assert "真实房价待查" in html
    assert "≈¥118" in html
    budget = html.split('id="cost"', 1)[1].split('</section>', 1)[0]
    assert '8,000' not in budget and '999' not in budget


def test_driving_reference_uses_minutes_and_only_the_days_known_locations():
    activities = [{"name": "熊猫基地", "evidence": {"data": {"location": "104.138176,30.740573"}}},
                  {"name": "武侯祠", "evidence": {"data": {"location": "104.047992,30.646168"}}}]
    receipt = {"server": "amap", "tool": "maps_direction_driving", "status": "ok", "observed_at": "2026-10-21T16:00:00+08:00",
               "arguments": {"origin": "104.138176,30.740573", "destination": "104.047992,30.646168"},
               "data": {"paths": [{"distance": "19238", "duration": "3220"}]}}
    rows = driving_references([receipt], activities)
    assert rows[0]["minutes"] == 54 and rows[0]["kilometers"] == "19.2"
    assert driving_references([receipt], activities[:1]) == []
    assert driving_references([receipt], list(reversed(activities))) == []


def test_legacy_sandbox_report_and_scorer_reject_live_before_reading_private_oracle(tmp_path):
    (tmp_path / "trajectory.json").write_text(json.dumps({"backend": "live", "training_eligible": False}))
    for action in (lambda: read_runs([tmp_path]), lambda: read_record(tmp_path, "test")):
        with pytest.raises(ValueError, match="Live"):
            action()
