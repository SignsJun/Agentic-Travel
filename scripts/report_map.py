"""Public itinerary geography for the report; never changes plans or scoring."""

import json
import math
from pathlib import Path

from travel_agent.upstream import UPSTREAM


def load_city_pois(city):
    from chinatravel.environment.language import CITY_NAMES, CITY_SLUGS

    slug = CITY_SLUGS[CITY_NAMES["zh"].index(city)]
    path = UPSTREAM / "chinatravel/environment/database/poi" / slug / "poi.json"
    return {p["name"]: p["position"] for p in json.loads(path.read_text())}


def valid_coordinate(value):
    return (isinstance(value, (tuple, list)) and len(value) == 2
            and all(isinstance(n, (int, float)) and math.isfinite(n) for n in value)
            and -90 <= value[0] <= 90 and -180 <= value[1] <= 180)


def itinerary_geography(plan, city, pois):
    """Preserve activity order, overnight origin, and explicit transport endpoints.

    A missing coordinate stays in the sequence so the UI never draws a false
    connection over it. Intercity legs have a separate, non-geographic ribbon.
    """
    days, previous_lodging = [], None
    for day in sorted(plan["itinerary"], key=lambda d: d["day"]):
        stops, intercity = [], []

        def stop(name, kind, start, end, activity_index, **extra):
            coord = pois.get(name)
            stops.append({"name": name, "kind": kind, "start_time": start, "end_time": end,
                          "activity_index": activity_index,
                          "coordinate": [coord[1], coord[0]] if valid_coordinate(coord) else None,
                          **extra})

        acts = day["activities"]
        if previous_lodging and acts and acts[0].get("position") != previous_lodging:
            stop(previous_lodging, "day_origin", "", "", None, carried_from_previous_day=True)
        for index, activity in enumerate(acts):
            kind = activity["type"]
            transports = activity.get("transports", [])
            if kind in {"train", "airplane"}:
                intercity.append({k: activity.get(k) for k in
                                  ("type", "start", "end", "start_time", "end_time", "TrainID", "FlightID")})
                # Only the destination-city station belongs on the local map.
                for endpoint in ("start", "end"):
                    name = activity[endpoint]
                    if name in pois:
                        stop(name, "station", activity["start_time"] if endpoint == "start" else activity["end_time"],
                             "", index, intercity_endpoint=endpoint, transport=transports)
            else:
                stop(activity["position"], kind, activity["start_time"], activity["end_time"], index,
                     transport=transports, cost=activity.get("cost", 0))
                if kind == "accommodation":
                    previous_lodging = activity["position"]
        for order, point in enumerate(stops, 1):
            point["order"] = order
        legs = []
        for a, b in zip(stops, stops[1:]):
            records = b.get("transport", [])
            # Display saved route facts, without inventing a road geometry.
            matched = (records if records and records[0].get("start") == a["name"]
                       and records[-1].get("end") == b["name"] else [])
            legs.append({"from": a["order"], "to": b["order"],
                         "drawable": bool(a["coordinate"] and b["coordinate"]),
                         "modes": list(dict.fromkeys(t["mode"] for t in matched)),
                         "distance_km": sum(t.get("distance", 0) for t in matched) if matched else None,
                         "cost": sum(t.get("cost", 0) for t in matched) if matched else None})
        days.append({"day": day["day"], "stops": stops, "legs": legs, "intercity": intercity,
                     "unmapped": [p["name"] for p in stops if not p["coordinate"]],
                     "local_distance_km": sum(t.get("distance", 0) for a in acts for t in a.get("transports", []))})
    return {"city": city, "coordinate_source": "ChinaTravel WorldEnv POI 原始坐标",
            "coordinate_note": "上游未声明坐标系；按原值落点，未做坐标偏移校正。", "days": days}


def load_basemap(path):
    if not path or not Path(path).is_file():
        return None
    data = json.loads(Path(path).read_text())
    if data.get("type") != "FeatureCollection" or not data.get("features"):
        raise ValueError("Map data must be a nonempty GeoJSON FeatureCollection")
    return data
