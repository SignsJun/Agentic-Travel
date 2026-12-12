"""Normalize official LiteAPI search quotes; no prebook/book operations."""

from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation

CITY_NAMES = dict(zip(["北京", "上海", "南京", "苏州", "杭州", "深圳", "成都", "武汉", "广州", "重庆"],
                      ["Beijing", "Shanghai", "Nanjing", "Suzhou", "Hangzhou", "Shenzhen", "Chengdu", "Wuhan", "Guangzhou", "Chongqing"]))


def guard_hotel_query(tool, args, task, catalog):
    if tool == "get_data_hotels":
        expected = CITY_NAMES.get(task["target_city"], task["target_city"])
        if str(args.get("cityName", "")).casefold() not in {expected.casefold(), task["target_city"].casefold()}:
            raise ValueError("Hotel catalog city must match the destination")
        if args.get("countryCode") != "CN":
            raise ValueError("This ChinaTravel hotel prototype requires countryCode=CN")
        args["cityName"] = expected
        for alternative in ("aiSearch", "placeId", "hotelIds", "latitude", "longitude", "zip"):
            if alternative in args:
                raise ValueError("Catalog search uses destination city only, without another location filter")
        args["limit"] = min(8, max(1, args.get("limit", 8)))
    elif tool == "get_data_hotel":
        if args.get("hotelId") not in catalog:
            raise ValueError("Hotel details must reference a previously returned provider hotelId")
    elif tool == "post_hotels_rates":
        if not task.get("hotel_occupancies") or not task.get("guest_nationality"):
            raise ValueError("Hotel quotes need explicit room occupants and guest nationality; do not infer them from people_number")
        if args.get("occupancies") != task["hotel_occupancies"] or args.get("guestNationality") != task["guest_nationality"]:
            raise ValueError("Hotel occupancy / nationality must match the explicit task")
        ids = args.get("hotelIds", [])
        if not ids or len(ids) > 5 or any(i not in catalog for i in ids):
            raise ValueError("Query 1..5 previously returned provider hotelIds; map POI IDs cannot substitute for them")
        checkin, checkout = date.fromisoformat(args["checkin"]), date.fromisoformat(args["checkout"])
        if not date.fromisoformat(task["departure_date"]) <= checkin < checkout <= date.fromisoformat(task["return_date"]):
            raise ValueError("Hotel dates must lie within the requested overnight stay period")
        if args.get("currency") != task.get("hotel_currency", "CNY"):
            raise ValueError("Hotel currency must match the task; do not silently convert currencies")
        for alternative in ("cityName", "latitude", "longitude", "placeId", "aiSearch", "iataCode"):
            if alternative in args:
                raise ValueError("Quote by known hotelIds only, without another location search")
        args.update(maxRatesPerHotel=2, includeHotelData=True, timeout=8)
    return args


def catalog_rows(data):
    return data.get("data", []) if isinstance(data, dict) and isinstance(data.get("data"), list) else []


def hotel_offers(receipt, catalog):
    args, data = receipt["arguments"], receipt["data"]
    offers = []
    for hotel in catalog_rows(data)[:5]:
        hotel_id = hotel.get("hotelId")
        if hotel_id not in catalog or hotel_id not in args["hotelIds"]:
            continue
        for offer in hotel.get("roomTypes", [])[:2]:
            if any(offer.get(k, args[k]) != args[k] for k in ("checkin", "checkout")):
                continue
            rates = offer.get("rates", [])
            if not offer.get("offerId") or len(rates) != len(args["occupancies"]):
                continue
            amounts = []
            for rate in rates:
                occupancy = args["occupancies"][len(amounts)]
                if (rate.get("adultCount", occupancy["adults"]) != occupancy["adults"] or
                    rate.get("childCount", len(occupancy.get("children", []))) != len(occupancy.get("children", []))):
                    break
                prices = [p for p in rate.get("retailRate", {}).get("total", []) if p.get("currency") == args["currency"]]
                try:
                    amount = Decimal(str(prices[0]["amount"]))
                    if not amount.is_finite() or amount < 0:
                        break
                    amounts.append(amount)
                except (IndexError, KeyError, InvalidOperation):
                    break
            if len(amounts) != len(rates):
                continue
            offers.append({"hotel_id": hotel_id, "hotel_name": catalog[hotel_id]["name"], "offer_id": offer["offerId"],
                           "checkin": args["checkin"], "checkout": args["checkout"],
                           "occupancies": deepcopy(args["occupancies"]), "guest_nationality": args["guestNationality"],
                           "total_for_stay": float(sum(amounts)), "currency": args["currency"],
                           "rooms": [{"name": r.get("name"), "board": r.get("boardName"),
                                      "cancellation_policies": r.get("cancellationPolicies"),
                                      "taxes_and_fees": r.get("retailRate", {}).get("taxesAndFees", [])} for r in rates],
                           "data_environment": receipt.get("data_environment", "unknown"),
                           "reservation_status": "not_booked"})
    return offers
