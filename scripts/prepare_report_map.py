"""Cache a small OSM vector basemap once; the generated report works offline."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import requests


QUERY = '''[out:json][timeout:40];(
way["highway"~"^(motorway|trunk|primary|secondary|tertiary)$"]({bbox});
way["waterway"~"^(river|canal)$"]({bbox});
way["natural"="water"]({bbox});
way["leisure"="park"]({bbox});
node["place"~"^(suburb|city_district)$"]({bbox});
);out geom;'''


def to_geojson(raw):
    features = []
    for element in raw["elements"]:
        tags = element.get("tags", {})
        name = tags.get("name:zh", tags.get("name", ""))
        if element["type"] == "node":
            geometry = {"type": "Point", "coordinates": [element["lon"], element["lat"]]}
            kind = "district"
        else:
            points = [[round(p["lon"], 6), round(p["lat"], 6)] for p in element.get("geometry", [])]
            if len(points) < 2:
                continue
            area = points[0] == points[-1] and ("natural" in tags or "leisure" in tags)
            kind = "park" if "leisure" in tags else "water" if "waterway" in tags or "natural" in tags else "road"
            geometry = {"type": "Polygon" if area else "LineString", "coordinates": [points] if area else points}
        features.append({"type": "Feature", "geometry": geometry,
                         "properties": {"kind": kind, "name": name, "class": tags.get("highway", "")}})
    return {"type": "FeatureCollection", "features": features}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bbox", default="30.53,103.94,30.82,104.21", help="south,west,north,east")
    parser.add_argument("--output", default="artifacts/maps/chengdu.geojson")
    parser.add_argument("--endpoint", default="https://overpass-api.de/api/interpreter")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    out = Path(args.output)
    if out.exists() and not args.refresh:
        print(f"Using cached basemap: {out}")
        return
    bbox = [float(n) for n in args.bbox.split(",")]
    if len(bbox) != 4 or not (-90 <= bbox[0] < bbox[2] <= 90 and -180 <= bbox[1] < bbox[3] <= 180):
        parser.error("Invalid south,west,north,east bounding box")
    query = QUERY.format(bbox=",".join(str(n) for n in bbox))
    response = requests.post(args.endpoint, data={"data": query}, timeout=55,
                             headers={"User-Agent": "Agentic-Travel-Report/0.1 (local research map export)"})
    response.raise_for_status()
    raw = response.json()
    if raw.get("remark"):
        raise RuntimeError(raw["remark"])
    data = to_geojson(raw)
    if not data["features"]:
        raise RuntimeError("Empty basemap response")
    data["metadata"] = {"source": "OpenStreetMap contributors", "source_url": "https://www.openstreetmap.org/copyright",
                        "license": "ODbL-1.0", "license_url": "https://opendatacommons.org/licenses/odbl/1-0/",
                        "endpoint": args.endpoint, "bbox": bbox,
                        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "osm_timestamp": raw.get("osm3s", {}).get("timestamp_osm_base"),
                        "query_sha256": hashlib.sha256(query.encode()).hexdigest()}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    print(f"Saved {len(data['features'])} map features to {out}")


if __name__ == "__main__":
    main()
