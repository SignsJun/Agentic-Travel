import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from report_map import itinerary_geography
from prepare_report_map import to_geojson


def activity(name, kind="attraction", **extra):
    return {"type": kind, "position": name, "start_time": "09:00", "end_time": "10:00", "transports": [], **extra}


def test_missing_and_invalid_coordinates_break_connections_without_changing_plan():
    plan = {"itinerary": [{"day": 1, "activities": [activity("A"), activity("Missing"), activity("B"), activity("Invalid")]}]}
    original = copy.deepcopy(plan)
    result = itinerary_geography(plan, "成都", {"A": [30.6, 104.1], "B": [30.7, 104.2], "Invalid": [float("nan"), 100]})
    day = result["days"][0]
    assert plan == original
    assert day["stops"][0]["coordinate"] == [104.1, 30.6]  # GeoJSON longitude first
    assert day["unmapped"] == ["Missing", "Invalid"]
    assert all(not leg["drawable"] for leg in day["legs"])
    assert [s["name"] for s in day["stops"]] == ["A", "Missing", "B", "Invalid"]


def test_overnight_origin_and_intercity_endpoints_stay_in_destination_city():
    inbound = {"type": "train", "start": "南京南站", "end": "成都东站", "start_time": "07:39", "end_time": "17:51"}
    outbound = {"type": "train", "start": "成都西站", "end": "南京站", "start_time": "18:23", "end_time": "03:39"}
    plan = {"itinerary": [{"day": 1, "activities": [inbound, activity("Hotel", "accommodation")]},
                          {"day": 2, "activities": [activity("Park"), outbound]}]}
    pois = {name: [30.6, 104.1] for name in ["成都东站", "成都西站", "Hotel", "Park"]}
    first, second = itinerary_geography(plan, "成都", pois)["days"]
    assert [s["name"] for s in first["stops"]] == ["成都东站", "Hotel"]
    assert [s["name"] for s in second["stops"]] == ["Hotel", "Park", "成都西站"]
    assert second["stops"][0]["carried_from_previous_day"]
    assert first["stops"][0]["start_time"] == "17:51"
    assert second["stops"][-1]["start_time"] == "18:23"
    assert second["intercity"][0]["end_time"] == "03:39"


def test_multileg_metro_uses_saved_transport_facts():
    transports = [{"start": "A", "end": "S1", "mode": "walk", "distance": .3, "cost": 0},
                  {"start": "S1", "end": "S2", "mode": "metro", "distance": 5, "cost": 3},
                  {"start": "S2", "end": "B", "mode": "walk", "distance": .2, "cost": 0}]
    plan = {"itinerary": [{"day": 1, "activities": [activity("A"), activity("B", transports=transports)]}]}
    day = itinerary_geography(plan, "成都", {"A": [30, 104], "B": [30.1, 104.1]})["days"][0]
    assert day["legs"][0]["distance_km"] == 5.5
    assert day["legs"][0]["modes"] == ["walk", "metro"]
    assert day["local_distance_km"] == 5.5


def test_osm_geometry_keeps_published_paths_and_whitelists_metadata():
    raw = {"elements": [{"type": "way", "id": 1, "tags": {"highway": "primary", "name": "Road", "private": "CANARY"},
                         "geometry": [{"lon": 104, "lat": 30}, {"lon": 104.1, "lat": 30.1}]},
                        {"type": "way", "id": 2, "tags": {"leisure": "park"}, "geometry": [
                            {"lon": 104, "lat": 30}, {"lon": 104.1, "lat": 30}, {"lon": 104, "lat": 30.1}, {"lon": 104, "lat": 30}]},
                        {"type": "node", "lat": 30, "lon": 104, "tags": {"place": "suburb", "name": "District"}}]}
    features = to_geojson(raw)["features"]
    assert [f["geometry"]["type"] for f in features] == ["LineString", "Polygon", "Point"]
    assert features[0]["geometry"]["coordinates"] == [[104, 30], [104.1, 30.1]]
    assert "CANARY" not in str(features)
