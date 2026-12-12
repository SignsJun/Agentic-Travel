"""Live proposals use dated evidence, not the benchmark's oracle or reward."""

from copy import deepcopy
from datetime import date, datetime, timedelta
import re
from zoneinfo import ZoneInfo

import jsonschema

from travel_agent.serialization import dumps
from travel_agent.live.hotels import guard_hotel_query, catalog_rows, hotel_offers
from travel_agent.live.places import daily_opening_matches, poi_category, poi_rows

VERSION = "live-mcp-episode-v1"


def local_tool(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required, "additionalProperties": False}}}


LOCAL_TOOLS = [
    local_tool("live_upsert_day", "逐日维护有日期的行程。rail_legs 仅引用实际查询的列车；无 place_ref 的市内活动明确标为待核实建议。",
               {"day": {"type": "integer", "minimum": 1}, "summary": {"type": "string", "maxLength": 600},
                "rail_legs": {"type": "array", "maxItems": 4, "items": {"type": "object", "properties": {
                    "entity_ref": {"type": "string"}, "seat_name": {"type": "string"}},
                    "required": ["entity_ref", "seat_name"], "additionalProperties": False}},
                "activities": {"type": "array", "maxItems": 12, "items": {"type": "object", "properties": {
                    "name": {"type": "string", "maxLength": 100}, "start_time": {"type": "string", "pattern": r"^([01]\d|2[0-3]):[0-5]\d$"},
                    "end_time": {"type": "string", "pattern": r"^([01]\d|2[0-3]):[0-5]\d$"}, "place_ref": {"type": "string"},
                    "traveler_note": {"type": "string", "maxLength": 120,
                                      "description": "给旅行者的一句简短游玩建议，不写价格、营业时间、未核实的事实或工具状态。"},
                    "activity_type": {"type": "string", "enum": ["sightseeing", "breakfast", "lunch", "dinner", "check_in", "check_out", "transfer", "walk"]}},
                    "required": ["name", "start_time", "end_time"], "additionalProperties": False}}},
               ["day", "summary", "rail_legs", "activities"]),
    local_tool("live_get_draft", "查看当前日期化行程草稿。", {}, []),
    local_tool("live_select_stay", "将已查询的酒店报价引用加入住宿计划；匹配入住离店日期和房间人数。不锁房、不预订。可重复选择同一引用刷新快照。",
               {"offer_ref": {"type": "string"}}, ["offer_ref"]),
    local_tool("live_select_lodging", "选择真实酒店地点作为住宿建议，须引用已查详情的酒店 POI；地图信息不代表指定日期的房价或房态，不预订。",
               {"place_ref": {"type": "string"}, "checkin": {"type": "string", "format": "date"},
                "checkout": {"type": "string", "format": "date"}}, ["place_ref", "checkin", "checkout"]),
    local_tool("live_check_draft", "检查往返日期、证据时效、交通衔接与市内地点核实情况；不调用沙盒 evaluator。", {}, []),
    local_tool("live_submit_plan", "提交当前版本的真实出行建议；没有订票动作，也没有 benchmark reward。往返列车证据需完整且未过期。",
               {"draft_version": {"type": "integer", "minimum": 1}}, ["draft_version"]),
]


def validate_task(task):
    result = {k: deepcopy(task[k]) for k in ("uid", "start_city", "target_city", "departure_date", "days", "people_number", "nature_language")}
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", result["departure_date"]):
        raise ValueError("departure_date must be YYYY-MM-DD, including the year")
    start = date.fromisoformat(result["departure_date"])
    if type(result["days"]) is not int or not 1 <= result["days"] <= 30 or type(result["people_number"]) is not int or not 1 <= result["people_number"] <= 20:
        raise ValueError("days must be 1..30 and people_number 1..20")
    if result["start_city"] == result["target_city"]:
        raise ValueError("This rail prototype requires different origin and destination cities")
    result["dates"] = [(start + timedelta(days=i)).isoformat() for i in range(result["days"])]
    result["return_date"] = result["dates"][-1]
    result["hotel_occupancies"] = deepcopy(task.get("hotel_occupancies"))
    result["guest_nationality"] = task.get("guest_nationality")
    result["hotel_currency"] = task.get("hotel_currency", "CNY")
    if result["hotel_occupancies"] is not None:
        rooms = result["hotel_occupancies"]
        if (not isinstance(rooms, list) or not 1 <= len(rooms) <= 5 or
            any(not isinstance(r, dict) or type(r.get("adults")) is not int or not 1 <= r["adults"] <= 6
                or not set(r) <= {"adults", "children"}
                or not isinstance(r.get("children", []), list)
                or any(type(age) is not int or not 0 <= age <= 17 for age in r.get("children", [])) for r in rooms)):
            raise ValueError("Specify 1..5 rooms, each with adult count and optional child ages")
        if sum(r["adults"] + len(r.get("children", [])) for r in rooms) != result["people_number"]:
            raise ValueError("Hotel room occupants must match people_number")
    if result["guest_nationality"] is not None and not re.fullmatch(r"[A-Z]{2}", result["guest_nationality"]):
        raise ValueError("guest_nationality must be an explicit ISO alpha-2 code")
    return result


class LiveTravelEnv:
    def __init__(self, mcp, task, *, max_steps=35, clock=None, evidence_ttl_seconds=1800, presale_days=15, require_places=False):
        self.require_places = require_places
        self.mcp, self.task = mcp, validate_task(task)
        self.max_steps, self.ttl, self.presale_days = max_steps, evidence_ttl_seconds, presale_days
        self.clock = clock or (lambda: datetime.now(ZoneInfo("Asia/Shanghai")))
        self.steps = self.version = 0
        self.days, self.evidence, self.receipts = {}, {}, []
        self.hotel_catalog, self.stays, self.lodging_places = {}, [], []
        self.city_aliases = {c: c for c in (self.task["start_city"], self.task["target_city"])}
        self.done = False
        self.schemas = mcp.schemas() + deepcopy(LOCAL_TOOLS)
        self.schema_by_name = {t["function"]["name"]: t["function"]["parameters"] for t in self.schemas}

    @property
    def draft(self):
        return {"backend": "live", "training_eligible": False, "task": self.task,
                "draft_version": self.version, "itinerary": [deepcopy(self.days[d]) for d in sorted(self.days)],
                "stays": deepcopy(self.stays), "lodging_places": deepcopy(self.lodging_places)}

    def observation(self, result):
        return {"version": VERSION, "backend": "live", "training_eligible": False, "task": self.task,
                "clock": self.clock().isoformat(timespec="seconds"), "providers": self.mcp.status,
                "episode": {"steps": self.steps, "remaining": max(0, self.max_steps - self.steps), "done": self.done},
                "draft_summary": {"draft_version": self.version, "filled_days": sorted(self.days)},
                "last_action_result": result,
                "limits": {"rail_presale_days_including_today": self.presale_days, "evidence_ttl_seconds": self.ttl,
                           "local_activities": "地点证据与建议分开；开放时间、酒店库存未核实，不能声称已预订。"}}

    @staticmethod
    def model_text(observation):
        return "[LIVE_TRAVEL_OBSERVATION_V1]\n" + dumps(observation)

    def _guard_query(self, name, args):
        tool = self.mcp.tools[name]
        if tool["server"] == "hotel":
            return guard_hotel_query(tool["remote_name"], args, self.task, self.hotel_catalog)
        if tool["server"] == "amap":
            if tool["remote_name"] == "maps_text_search":
                if args.get("city") not in (None, self.task["target_city"], self.task["target_city"] + "市"):
                    raise ValueError("POI search city must match the destination")
                args.update(city=self.task["target_city"], citylimit=True)
            elif tool["remote_name"] == "maps_search_detail":
                if not any(e["kind"] == "poi" and e["data"].get("id") == args["id"] for e in self.evidence.values()):
                    raise ValueError("POI details must reference an actually returned destination POI id")
        date_field = self.mcp.config["servers"][tool["server"]].get("date_fields", {}).get(tool["remote_name"])
        if date_field:
            day = date.fromisoformat(args[date_field])
            if day.isoformat() not in self.task["dates"]:
                raise ValueError("Query date must match a requested trip date; never substitute another date")
            today = self.clock().date()
            if not today <= day < today + timedelta(days=self.presale_days):
                raise ValueError("Date outside configured railway presale window; availability is not yet queryable (not sold out)")
        if tool["remote_name"] in {"get-tickets", "get-interline-tickets"}:
            origin = self.city_aliases.get(args["fromStation"])
            target = self.city_aliases.get(args["toStation"])
            if (origin, target) not in {(self.task["start_city"], self.task["target_city"]), (self.task["target_city"], self.task["start_city"])}:
                raise ValueError("Resolve station ownership first; query endpoints must match the trip's cities")
            args.update(format="json", limitedNum=min(8, max(1, args.get("limitedNum", 8))))
        return args

    def _register(self, receipt):
        data, tool, args = receipt.get("data"), receipt["tool"], receipt["arguments"]
        rows = []
        if receipt["status"] != "ok":
            return rows
        if receipt["server"] == "hotel":
            if tool == "get_data_hotels":
                for row in catalog_rows(data)[:8]:
                    if row.get("id") and row.get("name"):
                        self.hotel_catalog[row["id"]] = deepcopy(row)
                        rows.append({"hotel_id": row["id"], "name": row["name"], "source": "hotel_provider_catalog", "query_id": receipt["query_id"]})
            elif tool == "post_hotels_rates":
                for offer in hotel_offers(receipt, self.hotel_catalog):
                    ref = "live-e" + str(len(self.evidence) + 1).zfill(4)
                    record = {"entity_ref": ref, "kind": "hotel_offer", "data": offer, "query_id": receipt["query_id"],
                              "observed_at": receipt["observed_at"], "source_url": receipt.get("source_url")}
                    self.evidence[ref] = record
                    rows.append(record)
            return rows
        if tool in {"get-station-code-of-citys", "get-stations-code-in-city", "get-station-code-by-names"}:
            entries = list(data.items()) if isinstance(data, dict) else [(args.get("city"), row) for row in data] if isinstance(data, list) else []
            for key, row in entries:
                if not isinstance(row, dict):
                    continue
                city = args.get("city") or row.get("city") or key
                if city in (self.task["start_city"], self.task["target_city"]):
                    for alias in (row.get("station_code"), row.get("station_name"), row.get("station_name", "") + "站"):
                        if alias:
                            self.city_aliases[alias] = city
        if tool == "get-tickets" and isinstance(data, list):
            for row in data:
                if not isinstance(row, dict) or not all(k in row for k in ("start_date", "arrive_date", "start_train_code", "start_time", "arrive_time", "prices")):
                    continue
                if row["start_date"] != args["date"]:
                    continue  # Provider's originating date is not necessarily boarding date.
                ref = "live-e" + str(len(self.evidence) + 1).zfill(4)
                record = {"entity_ref": ref, "kind": "train", "data": deepcopy(row), "query_id": receipt["query_id"],
                          "observed_at": receipt["observed_at"], "source_url": receipt.get("source_url"),
                          "origin_city": self.city_aliases.get(args["fromStation"]), "target_city": self.city_aliases.get(args["toStation"])}
                self.evidence[ref] = record
                rows.append(record)
        if receipt["server"] == "amap":
            if isinstance(data, str):
                try:
                    import json
                    data = json.loads(data)
                except ValueError:
                    pass
            for row in poi_rows(data, tool, args):
                if isinstance(row, dict) and row.get("name") and row.get("id"):
                    ref = "live-e" + str(len(self.evidence) + 1).zfill(4)
                    record = {"entity_ref": ref, "kind": "poi", "data": deepcopy(row), "query_id": receipt["query_id"],
                              "observed_at": receipt["observed_at"], "source_url": receipt.get("source_url"),
                              "poi_category": poi_category(row), "detail_observed": tool == "maps_search_detail"}
                    self.evidence[ref] = record
                    rows.append(record)
        return rows

    def _day(self, args):
        day = args["day"]
        if day > self.task["days"]:
            raise ValueError("Day exceeds the requested itinerary")
        date_text = self.task["dates"][day - 1]
        legs, activities = [], []
        for choice in args["rail_legs"]:
            evidence = self.evidence.get(choice["entity_ref"])
            if not evidence or evidence["kind"] != "train":
                raise ValueError("Unknown train entity_ref; first query and read a train")
            row = evidence["data"]
            if row["start_date"] != date_text:
                raise ValueError("Train evidence is for a different date")
            seats = [s for s in row["prices"] if s["seat_name"] == choice["seat_name"]]
            if not seats:
                raise ValueError("Seat class was not returned by the provider")
            seat, count = seats[0], str(seats[0].get("num", ""))
            if count != "有" and not (count.isdigit() and int(count) >= self.task["people_number"]):
                raise ValueError("Selected seat availability is unavailable, unknown, or insufficient")
            legs.append({**deepcopy(evidence), "seat": deepcopy(seat), "quoted_total": round(seat["price"] * self.task["people_number"], 2),
                         "availability_note": "查询时刻的余票快照；尚未锁票或预订"})
        for activity in args["activities"]:
            if activity["end_time"] <= activity["start_time"]:
                raise ValueError("Local activity times must increase within the day")
            item = deepcopy(activity)
            purpose = activity.get("activity_type")
            if self.require_places and purpose not in {"transfer", "walk"}:
                if not purpose or not self.evidence.get(activity.get("place_ref"), {}).get("detail_observed"):
                    raise ValueError("Specify activity_type and use maps_text_search then maps_search_detail for a real place_ref. Only transfer/walk may omit place_ref.")
            if activity.get("place_ref"):
                evidence = self.evidence.get(activity["place_ref"])
                if not evidence or evidence["kind"] != "poi":
                    raise ValueError("Unknown POI place_ref")
                if activity.get("activity_type") in {"breakfast", "lunch", "dinner"} and evidence.get("poi_category") != "restaurant":
                    raise ValueError("A meal must reference a restaurant POI, not a hotel or sightseeing POI")
                if activity.get("activity_type") in {"breakfast", "lunch", "dinner"} and not evidence.get("detail_observed"):
                    raise ValueError("Read restaurant details before scheduling a meal")
                if activity.get("activity_type") in {"breakfast", "lunch", "dinner"} and daily_opening_matches(evidence["data"], activity["start_time"], activity["end_time"]) is False:
                    raise ValueError("Meal time falls outside the restaurant's observed daily opening hours")
                if activity.get("activity_type") in {"check_in", "check_out"} and evidence.get("poi_category") != "hotel":
                    raise ValueError("Check-in / check-out must reference a hotel POI")
                item.update(name=evidence["data"]["name"], verification="poi_observed_schedule_proposed", evidence=deepcopy(evidence))
            else:
                item["verification"] = "suggestion_pending_mcp"
            activities.append(item)
        return {"day": day, "date": date_text, "summary": args["summary"], "rail_legs": legs, "activities": activities}

    def check(self):
        errors, warnings = [], []
        for number in range(1, self.task["days"] + 1):
            if number not in self.days:
                errors.append(f"Missing day {number}")
        legs = [leg for day in self.days.values() for leg in day["rail_legs"]]
        for origin, target, wanted in [(self.task["start_city"], self.task["target_city"], self.task["departure_date"]),
                                        (self.task["target_city"], self.task["start_city"], self.task["return_date"])]:
            if not any(l["origin_city"] == origin and l["target_city"] == target and l["data"]["start_date"] == wanted for l in legs):
                errors.append(f"Missing dated train evidence: {origin} → {target} on {wanted}")
        occupied = []
        inbound = [l for l in legs if l["origin_city"] == self.task["start_city"]]
        outbound = [l for l in legs if l["origin_city"] == self.task["target_city"]]
        arrive = min((datetime.fromisoformat(l["data"]["arrive_date"] + "T" + l["data"]["arrive_time"]) for l in inbound), default=None)
        leave = max((datetime.fromisoformat(l["data"]["start_date"] + "T" + l["data"]["start_time"]) for l in outbound), default=None)
        for day in self.days.values():
            for leg in day["rail_legs"]:
                age = (self.clock() - datetime.fromisoformat(leg["observed_at"])).total_seconds()
                if age > self.ttl or age < 0:
                    errors.append("Stale train evidence: " + leg["entity_ref"])
                occupied.append((datetime.fromisoformat(leg["data"]["start_date"] + "T" + leg["data"]["start_time"]),
                                 datetime.fromisoformat(leg["data"]["arrive_date"] + "T" + leg["data"]["arrive_time"])))
            for act in day["activities"]:
                start = datetime.fromisoformat(day["date"] + "T" + act["start_time"])
                end = datetime.fromisoformat(day["date"] + "T" + act["end_time"])
                occupied.append((start, end))
                if arrive and start < arrive or leave and end > leave:
                    errors.append(f"Destination activity outside arrival/return window in day {day['day']}")
        occupied.sort()
        if any(b[0] < a[1] for a, b in zip(occupied, occupied[1:])):
            errors.append("Overlapping rail / local activities, including overnight arrivals")
        activities = [a for day in self.days.values() for a in day["activities"]]
        if self.require_places and not any(a.get("place_ref") for a in activities):
            errors.append("Include local activities with place_ref from maps_search_detail")
        unverified = sum(a["verification"] == "suggestion_pending_mcp" for a in activities)
        if unverified:
            warnings.append(f"{unverified} local activities are model suggestions awaiting POI / routing evidence")
        if not activities:
            warnings.append("Rail backbone only; no local activities have been planned")
        warnings.append("Seat availability and fares can change; hotel inventory, opening times, transfer buffers and purchases are not confirmed")
        nights = set()
        for stay in self.stays:
            age = (self.clock() - datetime.fromisoformat(stay["observed_at"])).total_seconds()
            if age > min(self.ttl, 900) or age < 0:
                errors.append("Stale hotel quote: " + stay["entity_ref"])
            checkin, checkout = date.fromisoformat(stay["data"]["checkin"]), date.fromisoformat(stay["data"]["checkout"])
            for offset in range((checkout - checkin).days):
                night = (checkin + timedelta(days=offset)).isoformat()
                if night in nights:
                    errors.append("Overlapping hotel stays: " + night)
                nights.add(night)
            if stay["data"]["data_environment"] != "production":
                warnings.append("Hotel quote is from provider test/unknown data, not verified live inventory")
        required_nights = set()
        if arrive and leave:
            required_nights = {(arrive.date() + timedelta(days=i)).isoformat() for i in range((leave.date() - arrive.date()).days)}
        if required_nights - nights:
            warnings.append("No selected hotel quote for nights: " + ", ".join(sorted(required_nights - nights)))
        return {"rail_and_date_checks_pass": not errors, "errors": errors, "warnings": warnings,
                "local_poi_evidence_complete": bool(activities) and not unverified,
                "hotel_quote_coverage_complete": bool(required_nights) and required_nights <= nights,
                "hotel_quotes_are_production": bool(self.stays) and all(s["data"]["data_environment"] == "production" for s in self.stays),
                "benchmark_evaluation": None, "reward": None, "training_eligible": False}

    async def step(self, action):
        if self.done:
            raise RuntimeError("Episode already ended")
        self.steps += 1
        name, args = action.get("name"), action.get("arguments")
        accepted = False
        try:
            if name not in self.schema_by_name:
                raise ValueError("Unknown / non-allow-listed tool")
            jsonschema.validate(args, self.schema_by_name[name])
            if name in self.mcp.tools:
                args = self._guard_query(name, deepcopy(args))
                receipt = await self.mcp.call(name, args)
                receipt["query_id"] = "live-q" + str(len(self.receipts) + 1).zfill(4)
                self.receipts.append(receipt)
                rows = self._register(receipt)
                result = {k: deepcopy(v) for k, v in receipt.items() if k != "raw_result"}
                if rows:
                    result["entities"] = rows
                    result.pop("data", None)
                    candidates = receipt.get("data")
                    if isinstance(candidates, dict):
                        candidates = candidates.get("data", candidates.get("pois"))
                    if isinstance(candidates, list):
                        result["returned_candidate_count"] = len(candidates)
                        result["visible_entity_count"] = len(rows)
                        result["candidate_details_limited"] = len(candidates) > len(rows)
                accepted = receipt["status"] in {"ok", "empty"}
            elif name == "live_upsert_day":
                candidate = self._day(args)
                self.days[args["day"]] = candidate
                self.version += 1
                result = {"status": "draft_updated", "day": candidate, "draft_version": self.version}
                accepted = True
            elif name == "live_get_draft":
                result, accepted = {"draft": self.draft}, True
            elif name == "live_select_lodging":
                place = self.evidence.get(args["place_ref"])
                if not place or place.get("poi_category") != "hotel" or not place.get("detail_observed"):
                    raise ValueError("Select a hotel POI whose details were actually observed")
                start, end = date.fromisoformat(args["checkin"]), date.fromisoformat(args["checkout"])
                if not date.fromisoformat(self.task["departure_date"]) <= start < end <= date.fromisoformat(self.task["return_date"]):
                    raise ValueError("Lodging dates must lie within the requested trip")
                lodging = {**deepcopy(place), "checkin": start.isoformat(), "checkout": end.isoformat(), "reservation_status": "not_booked"}
                self.lodging_places = [p for p in self.lodging_places if not (p["checkin"] < end.isoformat() and start.isoformat() < p["checkout"])] + [lodging]
                self.version += 1
                result, accepted = {"status": "lodging_place_selected", "lodging": lodging, "draft_version": self.version}, True
            elif name == "live_select_stay":
                quote = self.evidence.get(args["offer_ref"])
                if not quote or quote["kind"] != "hotel_offer":
                    raise ValueError("Select a previously observed hotel offer_ref; a map POI is not a dated room quote")
                start, end = quote["data"]["checkin"], quote["data"]["checkout"]
                replaced = [s["entity_ref"] for s in self.stays if s["data"]["checkin"] < end and start < s["data"]["checkout"]]
                self.stays = [s for s in self.stays if s["entity_ref"] not in replaced] + [deepcopy(quote)]
                self.version += 1
                result, accepted = {"status": "stay_selected", "quote": quote, "replaced_stay_refs": replaced, "draft_version": self.version}, True
            elif name == "live_check_draft":
                result, accepted = self.check(), True
            else:
                if args["draft_version"] != self.version:
                    raise ValueError("Submit must refer to the current draft_version")
                check = self.check()
                if not check["rail_and_date_checks_pass"]:
                    raise ValueError("Dated rail checks failed: " + "; ".join(check["errors"]))
                self.done = accepted = True
                result = {"status": "proposal_submitted", "checks": check, "message": "出行建议已提交；没有订票，未计算沙盒 reward。"}
        except (ValueError, KeyError, TypeError, jsonschema.ValidationError) as exc:
            result = {"status": "action_rejected", "error": str(exc)[:900], "draft_version": self.version}
        if self.steps >= self.max_steps and not self.done:
            self.done = True
            result["episode_stopped"] = "max_steps"
        return self.observation(result), {"accepted": accepted, "done": self.done}
