from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo
import asyncio

import pytest

from travel_agent.live.environment import LiveTravelEnv, validate_task
from travel_agent.live.hotels import guard_hotel_query, hotel_offers

TASK = validate_task({"uid": "hotel-test", "start_city": "南京", "target_city": "成都", "departure_date": "2026-10-24",
                     "days": 3, "people_number": 2, "nature_language": "test", "hotel_occupancies": [{"adults": 2}], "guest_nationality": "CN"})
CATALOG = {"provider-hotel-1": {"id": "provider-hotel-1", "name": "Fixture hotel"}}
ARGS = {"hotelIds": ["provider-hotel-1"], "occupancies": [{"adults": 2}], "guestNationality": "CN", "currency": "CNY",
        "checkin": "2026-10-24", "checkout": "2026-10-26"}


def receipt(environment="provider_test"):
    return {"status": "ok", "server": "hotel", "tool": "post_hotels_rates", "arguments": deepcopy(ARGS),
            "observed_at": "2026-10-21T12:00:00+08:00", "query_id": "live-q0001", "data_environment": environment,
            "data": {"data": [{"hotelId": "provider-hotel-1", "roomTypes": [{"offerId": "test-only-quote", "rates": [{
                "name": "Test twin room", "adultCount": 2, "childCount": 0, "boardName": "Room only",
                "retailRate": {"total": [{"amount": 800, "currency": "CNY"}], "taxesAndFees": []},
                "cancellationPolicies": {"refundableTag": "NRFN"}}]}]}]}}


def test_hotel_query_requires_explicit_party_dates_currency_and_supplier_ids():
    args = guard_hotel_query("post_hotels_rates", deepcopy(ARGS), TASK, CATALOG)
    assert args["maxRatesPerHotel"] == 2
    for changed in [{"hotelIds": ["amap-poi-id"]}, {"checkout": "2026-10-27"}, {"currency": "USD"},
                    {"occupancies": [{"adults": 1}]}, {"guestNationality": "US"}]:
        with pytest.raises(ValueError):
            guard_hotel_query("post_hotels_rates", {**ARGS, **changed}, TASK, CATALOG)
    with pytest.raises(ValueError, match="explicit"):
        guard_hotel_query("post_hotels_rates", deepcopy(ARGS), {**TASK, "guest_nationality": None}, CATALOG)


def test_quote_total_is_stay_total_not_multiplied_by_nights_or_guests():
    quote = hotel_offers(receipt(), CATALOG)[0]
    assert quote["total_for_stay"] == 800 and quote["currency"] == "CNY"
    assert quote["data_environment"] == "provider_test" and quote["reservation_status"] == "not_booked"
    assert quote["rooms"][0]["cancellation_policies"]["refundableTag"] == "NRFN"
    invalid = receipt()
    invalid["data"]["data"][0]["roomTypes"][0]["rates"][0]["adultCount"] = 1
    assert hotel_offers(invalid, CATALOG) == []


def test_stay_selection_only_accepts_observed_quotes_and_never_marks_test_data_live():
    class Broker:
        status = {"hotel": {"status": "connected", "data_environment": "provider_test"}}
        tools = {}
        def schemas(self): return []
    env = LiveTravelEnv(Broker(), TASK, clock=lambda: datetime(2026, 10, 21, 12, tzinfo=ZoneInfo("Asia/Shanghai")))
    env.hotel_catalog = deepcopy(CATALOG)
    quotes = env._register(receipt())
    assert len(quotes) == 1
    _, info = asyncio.run(env.step({"name": "live_select_stay", "arguments": {"offer_ref": "fake-poi-ref"}}))
    assert not info["accepted"] and env.version == 0
    _, info = asyncio.run(env.step({"name": "live_select_stay", "arguments": {"offer_ref": quotes[0]["entity_ref"]}}))
    assert info["accepted"] and len(env.draft["stays"]) == 1
    assert env.check()["hotel_quotes_are_production"] is False
    assert any("test/unknown" in w for w in env.check()["warnings"])
