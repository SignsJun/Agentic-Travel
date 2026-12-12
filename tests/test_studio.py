from datetime import timedelta
import json
from pathlib import Path
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import travel_studio as studio
from studio import planner
from studio.planner import check_request, Notice, today
from travel_agent.live.runner import write_json


def test_live_checks_whole_window_and_uses_explicit_inputs():
    plan = dict(city="苏州", origin="上海", departure="", days=2, people=1, preferences="园林")
    with pytest.raises(Notice, match="返程"):
        check_request(plan, {"date": str(today()+timedelta(days=14))})
    assert check_request(plan, {"date": str(today()), "people": 3})["people"] == 3
    with pytest.raises(Notice):
        studio.validate(dict(prompt="test", live=False, parent="../live"))


@pytest.fixture
def harness(monkeypatch, tmp_path):
    monkeypatch.setattr(studio, "JOBS", tmp_path)
    monkeypatch.setattr(studio, "SLOTS", MagicMock())
    request = dict(city="苏州", origin="上海", departure=str(today()), days=1, people=2, preferences="园林")
    monkeypatch.setattr(studio, "extract_request", lambda *args: request)
    mcp = MagicMock()
    mcp.return_value.__aenter__.return_value.status = {k: {"status": "connected"} for k in ("rail", "amap")}
    monkeypatch.setattr(planner, "LiveMCP", mcp)

    async def submitted(mcp, task, folder, **kwargs):
        trace = {"backend": "live", "training_eligible": False, "task": task, "status": "proposal_submitted",
                 "live_checks": {"rail_and_date_checks_pass": True}, "plan": {"itinerary": []}}
        write_json(folder / "trajectory.json", trace)
        write_json(folder / "evidence.json", [])
        return trace

    runner = AsyncMock(side_effect=submitted)
    monkeypatch.setattr(planner, "run_plan", runner)
    return runner, request


def generate(folder, **data):
    options = studio.validate({"prompt": "想去园林", **data})
    write_json(folder / "status.json", {"state": "running", "options": options})
    studio.generate(folder, options)
    return json.loads((folder / "status.json").read_text())


@pytest.mark.parametrize("mode", [{}, {"live": False}])
def test_default_and_old_clients_go_through_harness(tmp_path, harness, mode):
    runner, _ = harness
    result = generate(tmp_path, **mode)
    runner.assert_awaited_once()
    assert runner.await_args.kwargs["require_places"]
    assert result["state"] == "ready" and result["options"]["live"]
    assert "苏州" in (tmp_path / "index.html").read_text()


def test_edits_resume_compatible_runs_and_restart_after_party_change(tmp_path, harness):
    runner, request = harness
    parent = tmp_path / ("a" * 32)
    generate(parent)
    generate(tmp_path / "revision", parent=parent.name, prompt="晚一点出发")
    assert runner.await_args.kwargs["resume_from"] == parent
    assert "晚一点出发" in runner.await_args.kwargs["followup"]
    request["people"] = 3
    generate(tmp_path / "another", parent=parent.name)
    assert runner.await_args.kwargs["resume_from"] is None
    assert runner.await_args.args[1]["people_number"] == 3


@pytest.mark.parametrize("status,passed", [("draft_only", True), ("proposal_submitted", False)])
def test_no_html_or_fallback_when_submission_incomplete(tmp_path, harness, status, passed):
    runner, _ = harness
    runner.side_effect = None
    runner.return_value = {"backend": "live", "training_eligible": False, "status": status,
                           "live_checks": {"rail_and_date_checks_pass": passed}}
    item = generate(tmp_path)
    assert item["state"] == "error" and not (tmp_path / "index.html").exists()
    assert "核对" in item["message"]


def test_journal_orders_both_trains_and_keeps_place_evidence_separate_from_notes():
    from studio.journal import render
    task = dict(target_city="苏州", start_city="上海", departure_date="2026-12-18",
                return_date="2026-12-18", days=1, people_number=3)

    def train(code, start, end):
        return {"data": dict(start_date=task["departure_date"], arrive_date=task["return_date"],
                             start_time=start, arrive_time=end, from_station="上海", to_station="苏州",
                             start_train_code=code), "seat": dict(seat_name="二等座", price=35), "quoted_total": 105}

    meal = dict(name="小馆·苏帮菜(园林店)", activity_type="lunch", start_time="12:00", end_time="13:00",
                traveler_note="<script>bad()</script>", evidence={"data": dict(name="小馆·苏帮菜(园林店)",
                location="120.62,31.32", address="园林街一号", cost="68", type="餐饮服务")})
    day = dict(day=1, date=task["departure_date"], activities=[meal],
               rail_legs=[train("G123", "08:00", "08:30"), train("G456", "18:00", "18:30")])
    html = render({"task": task, "plan": {"itinerary": [day]}}, [])
    assert html.index("G123") < html.index("午饭去小馆") < html.index("G456")
    assert "园林街一号" in html and "https://uri.amap.com/marker?" in html
    assert "¥210" in html and "¥204" in html and "确认住宿" not in html
    assert "<script>bad()" not in html and "&lt;script&gt;bad()" in html


@pytest.mark.parametrize("destination,expected", [
    ("广西壮族自治区", "guangxi"), ("广西柳州市", "guangxi"), ("桂林市", "guangxi"),
    ("阳朔县", "guangxi"), ("广西壮族自治区北海市", "coast"), ("防城港", "coast"),
    ("苏州市", "suzhou"), ("陕西省西安市", "oldtown"), ("新目的地", "rail"),
])
def test_covers_are_local_and_match_the_library(destination, expected):
    from studio.render import select_cover
    import base64

    cover = select_cover(destination)
    assert cover.image == expected
    asset = studio.FILES[cover.thumbnail()["url"]]
    assert base64.b64encode(asset.read_bytes()).decode() in cover.artwork()


def test_legacy_library_uses_scenic_stops_not_departure_or_food(tmp_path):
    write_json(tmp_path / "status.json", dict(city="广西", options={"live": False}, state="ready"))
    stops = [dict(kind="交通", name="漓江站"), dict(kind="餐食", name="遇龙河小馆"),
             dict(kind="游览", name="涠洲岛")]
    write_json(tmp_path / "context.json", {"plan": {"itinerary": [dict(title="赶海", stops=stops)]}})
    item = studio.details(tmp_path)
    assert item["cover"]["url"] == "/covers/coast.jpg" and item["caption"] == "赶海"


def test_new_city_uses_poi_photo_over_embedded_rail_and_ignores_untrusted_urls():
    from studio.render import select_cover, stop_photo
    from studio.journal import render

    task = dict(target_city="长沙", start_city="苏州", departure_date="2026-12-18",
                return_date="2026-12-18", days=1, people_number=1)
    photo = "http://store.is.autonavi.com/showpic/123"
    poi = dict(name="橘子洲", photo=photo)
    stop = dict(name="橘子洲", activity_type="walk", start_time="10:00", end_time="11:00",
                evidence=dict(data=poi))
    day = dict(day=1, date=task["departure_date"], activities=[stop], rail_legs=[])
    plan = dict(itinerary=[day])
    cover = select_cover("长沙", plan)
    assert cover.image == "rail" and cover.thumbnail()["photo"] == "https" + photo[4:]
    html = render(dict(task=task, plan=plan), [])
    assert html.count(cover.photo) == 1 and "data:image/jpeg;base64," in html
    assert 'referrerpolicy="no-referrer"' in stop_photo(stop, select_cover("柳州"))
    for invalid in [None, [], "https://store.is.autonavi.com.evil/showpic/1", photo + "?key=x",
                    photo + '")', "javascript:alert(1)"]:
        poi["photo"] = invalid
        assert not select_cover("长沙", plan).photo and not stop_photo(stop, cover)
    poi.update(name="遇龙河竹筏", photo=photo)
    assert select_cover("广西", plan).image == "guangxi"
    stop.update(activity_type="lunch")
    assert not select_cover("长沙", plan).photo and select_cover("长沙", plan).image == "rail"
