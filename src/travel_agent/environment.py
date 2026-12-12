"""Episode state around the original WorldEnv, analogous to the shopping env.

The policy chooses entities, ordering, times and transport modes. This wrapper only
materializes prices, timetables and routes from WorldEnv's deterministic APIs.
"""

from copy import deepcopy
from dataclasses import dataclass, field
import math
import time
from uuid import uuid4

import jsonschema
import pandas as pd

from travel_agent import upstream
from chinatravel.environment.world_env import WorldEnv
from agent_env.tools import normalize_arguments
from travel_agent.evaluation import evaluate_terminal, public_checks, REWARD_VERSION
from travel_agent.serialization import jsonable, dumps
from travel_agent.tasks import public_task, task_hash
from travel_agent.tools import QUERY_TOOLS, SCHEMA_BY_NAME, TOOL_SCHEMAS, TOOL_SCHEMA_VERSION

OBSERVATION_VERSION = "travel-observation-v1.3"
ENVIRONMENT_VERSION = "chinatravel-episode-v1.3"


class ActionError(ValueError):
    """A policy action was rejected without changing the draft."""


@dataclass
class StepResult:
    observation: dict
    reward: float = 0.0
    terminated: bool = False
    truncated: bool = False
    info: dict = field(default_factory=dict)

    @property
    def done(self):
        return self.terminated or self.truncated

    def model_text(self):
        return "[TRAVEL_OBSERVATION_V1]\n" + dumps(self.observation)


class ChinaTravelEpisodeEnv:
    def __init__(self, *, lang="zh", max_steps=60, page_size=5, world_factory=WorldEnv):
        if lang not in {"zh", "en"} or max_steps < 1 or not 1 <= page_size <= 10:
            raise ValueError("Invalid language, step budget or page size")
        self.lang, self.max_steps, self.page_size = lang, int(max_steps), int(page_size)
        self.world_factory = world_factory
        self.world = None
        self.task = None
        self.closed = False

    def reset(self, task, seed=None):
        if self.task is not None and not self.closed and not self.done:
            raise RuntimeError("An active episode must be closed before reset")
        if not isinstance(task.get("hard_logic_py"), list) or not task["hard_logic_py"]:
            raise ValueError("Executable task annotations are required for terminal scoring")
        self.task = deepcopy(task)
        self.public_task = public_task(task)
        self.world = self.world_factory(lang=self.lang)
        self.episode_id, self.seed = str(uuid4()), seed
        self.closed = self.done = False
        self.steps = self.version = 0
        self.compact_days = {}
        self.entities, self.entity_keys, self.results = {}, {}, {}
        self.route_cache = {}
        self.events = []
        self.last_check = None
        self.final_evaluation = None
        self.draft = self._empty_plan()
        return StepResult(self._observation({"status": "ready", "message": "先查询真实实体与往返班次，再逐步填写每天行程。"}),
                          info={"episode_id": self.episode_id, "task_hash": task_hash(task), "seed": seed})

    def _empty_plan(self):
        return {"people_number": int(self.public_task["people_number"]),
                "start_city": self.public_task["start_city"], "target_city": self.public_task["target_city"],
                "itinerary": []}

    def close(self):
        if self.world is not None:
            self.world.reset()
        self.world = None
        self.closed = True

    def step(self, action):
        if self.task is None or self.closed:
            raise RuntimeError("reset must succeed before step")
        if self.done:
            raise RuntimeError("Episode is terminal; reset before step")
        self.steps += 1
        started = time.monotonic()
        name = action.get("name") if isinstance(action, dict) else None
        args = action.get("arguments", {}) if isinstance(action, dict) else {}
        before = self.version
        accepted = False
        reward = 0.0
        terminated = truncated = False
        info = {}
        try:
            if name not in SCHEMA_BY_NAME:
                raise ActionError("Unknown or private tool: " + str(name))
            jsonschema.validate(args, SCHEMA_BY_NAME[name])
            if name in QUERY_TOOLS:
                result = self._query(name, args)
            elif name == "next_page":
                result = self._page(args["result_id"], advance=True)
            elif name == "upsert_day":
                result = self._upsert_day(args["day"], args["activities"])
            elif name == "get_draft":
                day = args.get("day")
                if day is not None and day not in self.compact_days:
                    raise ActionError("该天尚未填写")
                result = {"draft": deepcopy(self.draft) if day is None else
                          {"day": day, "activities": deepcopy(self.compact_days[day])}}
            elif name == "check_draft":
                self.last_check = {"draft_version": self.version,
                                   **public_checks(self.public_task, self.draft, self.lang),
                                   "planning_review": self._planning_review()}
                result = deepcopy(self.last_check)
            elif name == "submit_plan":
                if args["draft_version"] != self.version or not self.draft["itinerary"]:
                    raise ActionError("Submit must reference the current non-empty draft_version")
                try:
                    self.final_evaluation = evaluate_terminal(self.task, self.draft, self.lang)
                except Exception as exc:
                    raise RuntimeError(f"Terminal evaluator failure: {type(exc).__name__}: {exc}") from exc
                reward = self.final_evaluation["reward"]
                terminated = True
                info["evaluation"] = deepcopy(self.final_evaluation)
                info["termination_reason"] = "submitted"
                result = {"status": "submitted", "message": "行程已提交，任务结束。"}
            accepted = True
        except (ActionError, jsonschema.ValidationError, KeyError, IndexError, TypeError, ValueError) as exc:
            message = exc.message if isinstance(exc, jsonschema.ValidationError) else str(exc)
            result = {"status": "action_rejected", "error": message[:1200],
                      "message": "本次调用未完成；草稿保持不变，请依据 observation 修正参数。"}
        except Exception as exc:
            # Data/service bugs are separately marked; they are not policy failures.
            truncated = True
            info.update(termination_reason="environment_error", infrastructure_invalid=True,
                        error=f"{type(exc).__name__}: {exc}")
            result = {"status": "environment_error", "message": "环境故障，轨迹不可用于训练。"}
        if not terminated and not truncated and self.steps >= self.max_steps:
            truncated = True
            reward = -0.5
            info["termination_reason"] = "max_steps"
        self.done = terminated or truncated
        info.update(accepted=accepted, draft_version_before=before, draft_version_after=self.version,
                    reward_version=REWARD_VERSION, infrastructure_invalid=info.get("infrastructure_invalid", False))
        self.events.append({"index": self.steps, "action": deepcopy(action), "accepted": accepted,
                            "draft_version_before": before, "draft_version_after": self.version,
                            "latency_seconds": round(time.monotonic() - started, 4)})
        return StepResult(self._observation(result), reward, terminated, truncated, info)

    def abort(self, reason, *, infrastructure_invalid=False):
        if self.task is None or self.closed or self.done:
            raise RuntimeError("Only a live episode can be aborted")
        self.done = True
        return StepResult(self._observation({"status": "stopped", "message": "本条轨迹已停止。"}),
                          0.0 if infrastructure_invalid else -0.5, truncated=True,
                          info={"termination_reason": reason, "infrastructure_invalid": infrastructure_invalid})

    def _query(self, name, args):
        spec = QUERY_TOOLS[name]
        args = normalize_arguments(spec, args)
        try:
            raw = spec.executor(self.world, args)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ActionError(f"WorldEnv 查询无效：{exc}") from exc
        if isinstance(raw, str) and any(term in raw.lower() for term in ("not found", "only support", "error", "invalid")):
            raise ActionError(raw)
        if isinstance(raw, pd.DataFrame):
            rid = f"q{len(self.results) + 1:04d}"
            self.results[rid] = {"records": jsonable(raw.to_dict("records")), "offset": 0,
                                 "tool": name, "arguments": deepcopy(args)}
            return self._page(rid)
        return {"status": "ok", "tool": name, "data": jsonable(raw)}

    def _page(self, result_id, advance=False):
        if result_id not in self.results:
            raise ActionError("Unknown result_id for this episode")
        record = self.results[result_id]
        if advance:
            record["offset"] += self.page_size
        offset = record["offset"]
        rows = []
        for row in record["records"][offset:offset + self.page_size]:
            visible = deepcopy(row)
            ref = self._entity_ref(record["tool"], record["arguments"], row)
            if ref:
                visible["entity_ref"] = ref
            # Coordinates/English aliases are not needed for choosing these entities.
            for key in ("lat", "lon", "hotelname_en"):
                visible.pop(key, None)
            rows.append(visible)
        return {"status": "ok" if rows else "empty_result", "tool": record["tool"],
                "result_id": result_id, "page": offset // self.page_size + 1,
                "total_rows": len(record["records"]), "has_next": offset + self.page_size < len(record["records"]),
                "rows": rows}

    def _entity_ref(self, tool_name, args, row):
        kind = ("attraction" if tool_name.startswith("attractions") else
                "accommodation" if tool_name.startswith("accommodations") else
                "restaurant" if tool_name.startswith("restaurants") else
                args.get("intercity_type") if tool_name == "intercity_transport_select" else None)
        if not kind:
            return None
        ident = row.get("id", row.get("TrainID", row.get("FlightID")))
        if ident is None:
            return None
        key = (kind, args.get("city", args.get("start_city")), args.get("end_city"), str(ident))
        if key not in self.entity_keys:
            ref = f"e{len(self.entities) + 1:04d}"
            self.entity_keys[key] = ref
            self.entities[ref] = {"kind": kind, "city": args.get("city"), "row": deepcopy(row)}
        return self.entity_keys[key]

    def _upsert_day(self, day, activities):
        if day > int(self.public_task["days"]):
            raise ActionError("day exceeds the public task's trip length")
        candidate = deepcopy(self.compact_days)
        candidate[day] = deepcopy(activities)
        # Build first, commit second: a missing reference or bad route cannot half-update a draft.
        materialized = self._materialize(candidate)
        self.compact_days, self.draft = candidate, materialized
        self.version += 1
        return {"status": "draft_updated", "day": day, "draft_version": self.version,
                "materialized_day": deepcopy(next(x for x in self.draft["itinerary"] if x["day"] == day))}

    def _materialize(self, days):
        plan = self._empty_plan()
        previous_position = previous_end = None
        people = plan["people_number"]
        for day in sorted(days):
            materialized = []
            for idx, chosen in enumerate(days[day]):
                ref = chosen["entity_ref"]
                if ref not in self.entities:
                    raise ActionError("Unknown entity_ref; query and read the entity first: " + ref)
                evidence = self.entities[ref]
                kind, row, typ = evidence["kind"], evidence["row"], chosen["type"]
                allowed = ({kind} if kind in {"train", "airplane", "attraction", "accommodation"} else
                           {"breakfast", "lunch", "dinner"})
                if kind == "accommodation":
                    allowed.add("breakfast")
                if typ not in allowed:
                    raise ActionError(f"Entity {ref} ({kind}) cannot be used as {typ}")
                if typ in {"train", "airplane"}:
                    unit = float(row["Cost"])
                    count = chosen.get("tickets", people)
                    activity = {"type": typ, "start": row["From"], "end": row["To"],
                                "start_time": row["BeginTime"], "end_time": row["EndTime"],
                                "price": unit, "tickets": count, "cost": round(unit * count, 2),
                                "TrainID" if typ == "train" else "FlightID": row["TrainID" if typ == "train" else "FlightID"]}
                    location, ending = row["From"], row["To"]
                else:
                    if "start_time" not in chosen or "end_time" not in chosen:
                        raise ActionError("Non-intercity activities require start_time and end_time")
                    self._minutes(chosen["start_time"])
                    self._minutes(chosen["end_time"])
                    unit = 0.0 if typ == "breakfast" and kind == "accommodation" else float(row["price"])
                    activity = {"type": typ, "position": row["name"], "start_time": chosen["start_time"],
                                "end_time": chosen["end_time"], "price": unit}
                    if typ == "attraction":
                        count = chosen.get("tickets", people)
                        activity["tickets"] = count
                    elif typ == "accommodation":
                        count = chosen.get("rooms", math.ceil(people / int(row["numbed"])))
                        activity.update(rooms=count, room_type=int(row["numbed"]))
                    else:
                        count = people
                    activity["cost"] = round(unit * count, 2)
                    location = ending = row["name"]
                route = []
                if previous_position and previous_position != location:
                    if "transport_mode" not in chosen:
                        raise ActionError(f"Day {day} activity {idx + 1}: choose transport_mode from {previous_position} to {location}")
                    depart = chosen.get("departure_time", previous_end if idx else "06:00")
                    route = self._route(previous_position, location, depart, chosen["transport_mode"],
                                        people, chosen.get("cars", math.ceil(people / 4)))
                activity["transports"] = route
                materialized.append(activity)
                previous_position, previous_end = ending, activity["end_time"]
            plan["itinerary"].append({"day": day, "activities": materialized})
        return plan

    @staticmethod
    def _minutes(value):
        try:
            hour, minute = map(int, value.split(":"))
            if not 0 <= hour < 48 or not 0 <= minute < 60:
                raise ValueError
            return hour * 60 + minute
        except (ValueError, AttributeError) as exc:
            raise ActionError("Invalid HH:MM time: " + str(value)) from exc

    def _route(self, start, end, depart, mode, people, cars):
        self._minutes(depart)
        key = (start, end, depart, mode)
        if key not in self.route_cache:
            try:
                result = self.world.transportation.goto(self.public_task["target_city"], start, end, depart, mode)
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                raise ActionError("WorldEnv.goto 无法计算该路线：" + str(exc)) from exc
            if not isinstance(result, list) or not result:
                raise ActionError(f"WorldEnv.goto returned no route: {start} -> {end}, {depart}, mode={mode}; choose a different transport mode for this leg")
            self.route_cache[key] = jsonable(result)
        route = deepcopy(self.route_cache[key])
        for leg in route:
            unit = float(leg["cost"])
            leg["price"] = unit
            if leg["mode"] == "metro":
                leg["tickets"] = people
                leg["cost"] = round(unit * people, 2)
            elif leg["mode"] == "taxi":
                leg["cars"] = cars
                leg["cost"] = round(unit * cars, 2)
            else:
                leg["cost"] = 0.0
        return route

    def _planning_review(self):
        """Public default targets; explicit user exceptions remain the actor's decision."""
        days = []
        for number in range(1, int(self.public_task["days"]) + 1):
            activities = next((d["activities"] for d in self.draft["itinerary"] if d["day"] == number), [])
            counts = {kind: sum(a["type"] == kind for a in activities) for kind in ("breakfast", "lunch", "dinner")}
            attractions = len({a["position"] for a in activities if a["type"] == "attraction"})
            days.append({"day": number, "distinct_attractions": attractions,
                         "below_default_sightseeing_minimum": attractions < 2,
                         "sightseeing_target_shortfall": max(0, 4 - attractions),
                         "missing_meals": [kind for kind, count in counts.items() if count == 0],
                         "duplicate_meals": [kind for kind, count in counts.items() if count > 1]})
        default_met = all(not d["below_default_sightseeing_minimum"] and not d["missing_meals"]
                          and not d["duplicate_meals"] for d in days)
        return {"scope": "公开默认规划目标，不是官方有效性或奖励；明确用户例外优先，适用例外时由 Actor 说明。",
                "minimum_attractions_per_sightseeing_day": 2, "days": days,
                "preferred_attractions_per_sightseeing_day": 4,
                "default_targets_met": default_met,
                "preferred_target_met": default_met and all(d["sightseeing_target_shortfall"] == 0 for d in days)}

    def _observation(self, result):
        days = []
        total = 0.0
        for day in self.draft["itinerary"]:
            acts = []
            for idx, activity in enumerate(day["activities"]):
                route = activity["transports"]
                cost = activity["cost"] + sum(t["cost"] for t in route)
                total += cost
                acts.append({"index": idx + 1, "type": activity["type"],
                             "position": activity.get("position", activity.get("start", "") + "→" + activity.get("end", "")),
                             "time": activity["start_time"] + "-" + activity["end_time"], "cost_with_transport": round(cost, 2),
                             "arrival_time": route[-1]["end_time"] if route else None})
            days.append({"day": day["day"], "activities": acts})
        # Public arithmetic only: no new model, tool call, scoring gate or reward.
        meal_types = ("breakfast", "lunch", "dinner")
        meal_coverage = []
        for day_number in range(1, int(self.public_task["days"]) + 1):
            activities = next((d["activities"] for d in self.draft["itinerary"] if d["day"] == day_number), [])
            counts = {kind: sum(a["type"] == kind for a in activities) for kind in meal_types}
            meal_coverage.append({"day": day_number, "counts": counts,
                                  "missing": [kind for kind, count in counts.items() if count == 0],
                                  "duplicates": [kind for kind, count in counts.items() if count > 1],
                                  "complete": all(count == 1 for count in counts.values())})
        return jsonable({"observation_version": OBSERVATION_VERSION,
                         "task_public": self.public_task,
                         "episode": {"step": self.steps, "steps_remaining": max(0, self.max_steps - self.steps),
                                     "draft_version": self.version, "done": self.done},
                         "last_action_result": result,
                         "draft_summary": {"days": days, "filled_days": len(days), "expected_days": self.public_task["days"],
                                           "meal_coverage": meal_coverage,
                                           "estimated_cost_of_filled_items": round(total, 2)},
                         "known_entities": [{"entity_ref": ref, "kind": e["kind"],
                                             "name": e["row"].get("name", e["row"].get("TrainID", e["row"].get("FlightID")))}
                                            for ref, e in self.entities.items()],
                         "public_check": ({"draft_version": self.last_check["draft_version"],
                                            "current": self.last_check["draft_version"] == self.version,
                                            "commonsense_pass": self.last_check["commonsense_pass"],
                                            "default_targets_met": self.last_check["planning_review"]["default_targets_met"],
                                            "preferred_target_met": self.last_check["planning_review"]["preferred_target_met"]} if self.last_check else None),
                         "available_actions": [] if self.done else list(SCHEMA_BY_NAME)})
