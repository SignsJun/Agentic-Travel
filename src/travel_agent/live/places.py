"""Identify actual map POIs without treating them as bookable inventory."""

from copy import deepcopy
import re


def poi_category(poi):
    codes = str(poi.get("typecode", "")).split("|")
    types = str(poi.get("type", ""))
    if any(code.startswith("05") for code in codes) or "餐饮服务" in types:
        return "restaurant"
    if any(code.startswith("10") for code in codes) or "住宿服务" in types:
        return "hotel"
    return "place"


def poi_rows(data, tool, arguments):
    if not isinstance(data, dict):
        return []
    if tool == "maps_search_detail":
        # The official MCP returns a single object, not the search's pois array.
        return [deepcopy(data)] if data.get("id") == arguments.get("id") and data.get("name") else []
    rows = data.get("pois", [])
    return [deepcopy(row) for row in rows[:8] if isinstance(row, dict) and row.get("id") and row.get("name")]


def daily_opening_matches(poi, start, end):
    """Check only unambiguous daily hours; special dates remain unverified."""
    weekly = str(poi.get("opentime2", ""))
    if "24小时" in weekly:
        return True
    if "周一至周日" not in weekly and "每天" not in weekly:
        return None
    hours = str(poi.get("open_time", "")) or weekly
    ranges = re.findall(r"(\d{2}:\d{2})\s*[-~至]\s*(\d{2}:\d{2})", hours)
    if not ranges:
        return None
    return any(a <= start and end <= b if a < b else start >= a or end <= b for a, b in ranges)
