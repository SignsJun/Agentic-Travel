"""Build a portable, traveler-facing itinerary from recorded live evidence."""

import argparse
import base64
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from html import escape
import json
from math import ceil
from pathlib import Path
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from travel_agent.upstream import ROOT
from travel_agent.live.places import poi_category

TEMPLATES = ROOT / "scripts/templates"


def esc(value):
    return escape(str(value if value is not None else ""), quote=True)


def money(value):
    amount = Decimal(str(value))
    return f"{amount:,.0f}" if amount == amount.to_integral() else f"{amount:,.2f}"


def number(value):
    try:
        amount = Decimal(str(value))
        return amount if amount.is_finite() and amount >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def day_date(value):
    parsed = date.fromisoformat(value)
    return f'{parsed.month}月{parsed.day}日', "周" + "一二三四五六日"[parsed.weekday()]


def observation_time(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(ZoneInfo("Asia/Shanghai"))
        return parsed.strftime("%m-%d %H:%M") + "（北京时间）"
    except (TypeError, ValueError):
        return "查询时间未记录"


def icon(name):
    return f'<svg class="icon" aria-hidden="true"><use href="#i-{name}"></use></svg>'


def activity_name(value):
    # Put repeated provenance notes in a legible, explicit status line.
    return re.sub(r"[（(](?:待核实建议|待核实|建议)[）)]", "", value).strip()


def activity_kind(name, activity=None):
    activity = activity or {}
    purpose = activity.get("activity_type")
    category = poi_category(activity.get("evidence", {}).get("data", {}))
    if purpose in {"breakfast", "lunch", "dinner"} or category == "restaurant":
        return "meal", {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}.get(purpose, "用餐")
    if purpose in {"check_in", "check_out"} or category == "hotel":
        return "stay", {"check_in": "入住", "check_out": "退房"}.get(purpose, "住宿 / 接驳")
    if purpose == "transfer":
        return "train", "接驳"
    if any(word in name for word in ("早餐", "午餐", "晚餐", "火锅", "川菜")):
        return "meal", "用餐"
    if any(word in name for word in ("酒店", "退房", "入住")):
        return "stay", "住宿 / 接驳"
    if any(word in name for word in ("车站", "东站", "南站", "出发")):
        return "train", "交通"
    return "pin", "游览"


def map_url(poi):
    location = str(poi.get("location", ""))
    if not re.fullmatch(r"-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?", location):
        return None
    lon, lat = map(float, location.split(","))
    if not -180 <= lon <= 180 or not -90 <= lat <= 90:
        return None
    return "https://uri.amap.com/marker?" + urlencode({"position": location, "name": poi.get("name", ""), "src": "agentictravel", "coordinate": "gaode", "callnative": "0"})


def map_link(poi):
    url = map_url(poi)
    return f'<a class="place-map" href="{esc(url)}" target="_blank" rel="noopener">高德地图 {icon("arrow")}</a>' if url else ''


def place_facts(evidence, restaurant=False):
    poi = evidence.get("data", {})
    rows = [('地址', poi.get('address') or '地址未返回')]
    if restaurant:
        rows.append(('营业时间', poi.get('opentime2') or poi.get('open_time') or '尚未查到，请到店前确认'))
        cost = number(poi.get('cost'))
        rows.append(('人均参考', '¥' + money(cost) if cost is not None and cost > 0 else '暂无消费参考'))
    if poi.get('tel'):
        rows.append(('电话', poi['tel']))
    facts = ''.join(f'<div><dt>{esc(label)}</dt><dd>{esc(value)}</dd></div>' for label, value in rows)
    return f'<dl class="place-facts">{facts}</dl><div class="place-source"><small>高德地图 · 查询于 {esc(observation_time(evidence.get("observed_at")))}</small>{map_link(poi)}</div>'


def driving_references(receipts, activities):
    locations = {}
    positions = {}
    for index, activity in enumerate(activities):
        location = activity.get('evidence', {}).get('data', {}).get('location')
        if isinstance(location, str) and location:
            locations[location] = activity['name']
            positions.setdefault(location, []).append(index)
    found = {}
    for receipt in receipts:
        if receipt.get('server') != 'amap' or receipt.get('tool') != 'maps_direction_driving' or receipt.get('status') != 'ok':
            continue
        args, data = receipt.get('arguments', {}), receipt.get('data')
        if not isinstance(data, dict) or args.get('origin') not in locations or args.get('destination') not in locations:
            continue
        if not any(start < end for start in positions[args['origin']] for end in positions[args['destination']]):
            continue
        paths = data.get('paths', [])
        if not paths:
            continue
        seconds, meters = number(paths[0].get('duration')), number(paths[0].get('distance'))
        if seconds is None or meters is None:
            continue
        pair = args['origin'], args['destination']
        found[pair] = {'origin': locations[pair[0]], 'destination': locations[pair[1]], 'minutes': ceil(seconds / 60),
                       'kilometers': f'{meters / 1000:.1f}', 'observed_at': observation_time(receipt.get('observed_at'))}
    return list(found.values())


def rail_card(leg, people, destination):
    row, seat = leg["data"], leg["seat"]
    label = "去程" if leg.get("target_city") == destination else "返程" if leg.get("origin_city") == destination else "乘车"
    quoted, unit = number(leg.get("quoted_total")), number(seat.get("price"))
    available = seat.get("num")
    availability = "查询时有票" if available == "有" or str(available).isdigit() and int(available) > 0 else "余票待复查"
    duration = str(row.get("lishi", ""))
    if re.fullmatch(r"\d+:\d{2}", duration):
        hours, minutes = map(int, duration.split(":"))
        duration = f"{hours}小时{minutes:02d}分"
    price = f'¥{money(unit)}<small>/ 人</small>' if unit is not None else '票价待确认'
    total = f'{people} 人合计 ¥{money(quoted)}' if quoted is not None else '总价待确认'
    return f'''<article class="ticket">
      <div class="ticket-top"><span class="ticket-label">{icon('train')}{label} · {esc(day_date(row['start_date'])[0])}</span><span class="availability">{esc(availability)}</span></div>
      <div class="ticket-route"><div><strong>{esc(row['start_time'])}</strong><span>{esc(row.get('from_station'))}</span></div>
        <div class="ticket-middle"><b>{esc(row.get('start_train_code'))}</b><div class="rail-line"><i></i>{icon('arrow')}<i></i></div><small>{esc(duration)}</small></div>
        <div class="arrival"><strong>{esc(row['arrive_time'])}</strong><span>{esc(row.get('to_station'))}</span></div></div>
      <div class="ticket-bottom"><span>{esc(seat.get('seat_name'))}<small>{esc(total)}</small></span><div class="ticket-price">{price}</div></div>
      <details class="quote-detail"><summary>票价与出行说明 {icon('chevron')}</summary><p>出发 {esc(row['start_date'])} · 到达 {esc(row['arrive_date'])}<br>查询于 {esc(observation_time(leg.get('observed_at')))}。价格与余票可能变化，尚未锁票或预订。</p></details>
    </article>'''


def render(trace, receipts):
    task, plan = trace["task"], trace.get("plan") or {}
    itinerary = plan.get("itinerary", [])
    people, city = task["people_number"], task["target_city"]
    all_legs = [leg for day in itinerary for leg in day.get("rail_legs", [])]
    amounts = [number(leg.get("quoted_total")) for leg in all_legs]
    rail_total = sum((amount for amount in amounts if amount is not None), Decimal(0))
    has_price = bool(amounts) and all(amount is not None for amount in amounts)
    complete_rail = bool(trace.get("live_checks", {}).get("rail_and_date_checks_pass")) and has_price
    nights = max(0, int(task["days"]) - 1)
    dates = f'{date.fromisoformat(task["departure_date"]).strftime("%Y.%m.%d")} — {date.fromisoformat(task["return_date"]).strftime("%m.%d")}'
    tabs, panels, overview, restaurants = [], [], [], {}
    meal_reference, meal_reference_complete, meal_count = Decimal(0), True, 0
    text_lines = [f'寻游 · {task["start_city"]} → {city}', f'{dates} · {task["days"]}天{nights}晚 · {people}人', '行程建议，尚未预订。']
    for index, day in enumerate(itinerary):
        day_id = int(day["day"])
        day_label, weekday = day_date(day["date"])
        activities = day.get("activities", [])
        outbound = any(leg.get("target_city") == city for leg in day.get("rail_legs", []))
        returning = any(leg.get("origin_city") == city for leg in day.get("rail_legs", []))
        sights = [activity_name(a["name"]) for a in activities if a.get("activity_type") == "sightseeing"]
        short = "当日往返" if returning and outbound else "启程返家" if returning else "抵达" + city if outbound else "市内游览"
        title = " · ".join(sights[:2]) or short
        subtitle = "按当地时间排列，接驳时长请以当天路况为准。"
        if day.get('rail_legs'):
            subtitle += ' 乘车期间餐食自行准备，车上餐费另计。'
        tabs.append(f'''<button class="day-tab" type="button" role="tab" id="tab-{day_id}" aria-controls="day-{day_id}" aria-selected="{'true' if index == 0 else 'false'}" tabindex="{0 if index == 0 else -1}"><span>DAY {day_id:02d}</span><strong>{esc(day_label)}</strong><small>{esc(short)}</small></button>''')
        items = []
        text_lines.extend(["", f'DAY {day_id} · {day["date"]} · {title}'])
        for activity in activities:
            name = activity_name(activity["name"])
            if activity.get('activity_type') == 'transfer':
                name = re.sub(r'[（(].*?[）)]', '', name).strip()
            kind, kind_label = activity_kind(name, activity)
            evidence = activity.get("evidence", {})
            poi = evidence.get("data", {})
            if kind == 'meal':
                meal_count += 1
                cost = number(poi.get('cost')) if poi_category(poi) == 'restaurant' else None
                if cost is not None and cost > 0:
                    meal_reference += cost * Decimal(str(people))
                else:
                    meal_reference_complete = False
            status = '地点已查，开放与接驳待确认' if activity.get("place_ref") else '地点与接驳待确认'
            if activity.get('activity_type') == 'transfer':
                status = '接驳时段为建议 · 以当天路况为准'
            if activity.get("place_ref") and poi_category(poi) == 'restaurant':
                status = '餐厅资料已查询 · 未订座'
                entry = restaurants.setdefault(poi['id'], {'evidence': evidence, 'visits': []})
                if evidence.get('detail_observed'):
                    entry['evidence'] = evidence
                entry['visits'].append(f'第{day_id}天 · {kind_label}')
            elif activity.get("place_ref") and poi_category(poi) == 'hotel':
                status = '酒店地点已查询 · 未预订'
            elif evidence.get('detail_observed') and (poi.get('opentime2') or poi.get('open_time')):
                status = '地点与开放资料已查询 · 预约及接驳请确认'
            address = f'<div class="activity-place"><span>{icon("pin")}{esc(poi["address"])}</span>{map_link(poi)}</div>' if poi.get('address') else ''
            if kind == 'pin' and (poi.get('opentime2') or poi.get('open_time')):
                address += f'<p class="sight-hours">开放参考：{esc(poi.get("opentime2") or poi.get("open_time"))}</p>'
            items.append(f'''<li class="activity {kind}"><div class="activity-time"><strong>{esc(activity['start_time'])}</strong><small>{esc(activity['end_time'])}</small></div><span class="activity-icon">{icon(kind)}</span><div class="activity-body"><div class="activity-title"><h4>{esc(name)}</h4><span class="kind">{kind_label}</span></div><p>{status}</p>{address}</div></li>''')
            text_lines.append(f'{activity["start_time"]}–{activity["end_time"]} {name}（{status}）')
            if poi.get('address'):
                text_lines.append('地址：' + poi['address'])
            if kind == 'pin' and (poi.get('opentime2') or poi.get('open_time')):
                text_lines.append('开放参考：' + str(poi.get('opentime2') or poi.get('open_time')))
            if poi_category(poi) == 'restaurant':
                text_lines.append('营业时间：' + str(poi.get('opentime2') or poi.get('open_time') or '未知，请确认'))
                cost = number(poi.get('cost'))
                text_lines.append('人均参考：¥' + money(cost) if cost is not None and cost > 0 else '人均参考：暂无')
        for leg in day.get("rail_legs", []):
            row = leg["data"]
            text_lines.append(f'高铁 {row["start_train_code"]} {row["from_station"]} {row["start_time"]} → {row["to_station"]} {row["arrive_time"]}（{row["start_date"]}出发，{row["arrive_date"]}到达，报价与余票请复查）')
        routes = driving_references(receipts, activities)
        route_notes = ''.join(f'<div class="route-reference">{icon("arrow")}<div><strong>{esc(r["origin"])} → {esc(r["destination"])}</strong><p>驾车参考约 {r["minutes"]} 分钟 · {esc(r["kilometers"])} 公里</p><small>高德地图 · {esc(r["observed_at"])} 查询 · 按查询时路况估算，出发日请重新导航。</small></div></div>' for r in routes)
        for r in routes:
            text_lines.append(f'地图驾车参考：{r["origin"]} → {r["destination"]}，约{r["minutes"]}分钟、{r["kilometers"]}公里（按查询时路况，出发日请重新导航）')
        route_names = [activity_name(a["name"]) for a in activities if activity_kind(a["name"], a)[0] == "pin"]
        route = "".join(f'<span>{esc(name)}</span>' for name in route_names)
        route_html = f'<div class="route-strip" aria-label="游览顺序">{route}</div>' if route else ''
        rail_note = ''
        for leg in day.get("rail_legs", []):
            row = leg["data"]
            rail_note += f'<a class="day-rail" href="#transport">{icon("train")}<span>{esc(row["start_train_code"])} · {esc(row["from_station"])} {esc(row["start_time"])} → {esc(row["to_station"])} {esc(row["arrive_time"])}</span>{icon("arrow")}</a>'
        panels.append(f'''<article class="day-panel" id="day-{day_id}" role="tabpanel" aria-labelledby="tab-{day_id}" tabindex="0" {"hidden" if index else ""}><div class="day-heading"><span class="day-number">{day_id:02d}</span><div><p class="eyebrow">{esc(day_label)} / {weekday}</p><h3>{esc(title)}</h3></div></div><p class="day-subtitle">{esc(subtitle)}</p>{rail_note}{route_html}{route_notes}<ol class="timeline">{''.join(items) or '<li class="empty">这一天的详细安排还待补充。</li>'}</ol></article>''')
        overview.append(f'<button type="button" class="overview-stop" data-open-day="{day_id}"><span>D{day_id}</span><div><strong>{esc(short)}</strong><small>{esc(day_label)} · {weekday}</small></div>{icon("arrow")}</button>')

    food_cards = []
    for entry in restaurants.values():
        evidence = entry['evidence']
        poi = evidence['data']
        visits = ' / '.join(dict.fromkeys(entry['visits']))
        food_cards.append(f'<article class="restaurant-card"><div class="restaurant-top"><span class="food-icon">{icon("meal")}</span><span class="meal-visits">{esc(visits)}</span></div><h3>{esc(poi["name"])}</h3>{place_facts(evidence, restaurant=True)}</article>')
    food_html = '<div class="restaurant-grid">' + ''.join(food_cards) + '</div>' if food_cards else '<div class="food-empty"><p>具体餐厅门店还待查询。</p><small>用餐时段已安排，餐厅名称、地址与消费参考尚未确认。</small></div>'
    lodging_cards = []
    rooms = task.get('hotel_occupancies') or []
    party = ' / '.join(f'{room["adults"]}位成人' + (f'、{len(room.get("children", []))}位儿童' if room.get('children') else '') for room in rooms)
    party_label = f'{len(rooms)}间房 · {party}' if rooms else '房间与入住人数待确认'
    for lodging in plan.get('lodging_places', []):
        poi = lodging['data']
        lodging_cards.append(f'''<article class="lodging-card"><div class="lodging-top"><span class="stay-icon">{icon('stay')}</span><span class="pill">真实酒店地点</span></div><h3>{esc(poi['name'])}</h3><p class="lodging-dates">{esc(lodging['checkin'])} 入住 → {esc(lodging['checkout'])} 离店<br>{esc(party_label)} · 未预订</p>{place_facts(lodging)}<p class="lodging-price-note">地图资料已查询；指定日期的房价与房态请查看下方报价状态。</p></article>''')
        text_lines.extend(['', f'住宿建议：{poi["name"]}', f'{lodging["checkin"]} 入住 → {lodging["checkout"]} 离店 · {party_label}', '地址：' + str(poi.get('address') or '未返回'), '酒店地点已查询；未预订，真实房价与库存待确认。'])

    stays, stay_totals = [], []
    for stay in plan.get("stays", []):
        quote = stay["data"]
        production = quote.get("data_environment") == "production"
        status = "已查询报价 · 未预订" if production else "测试报价 · 不代表真实房态"
        room_names = ' / '.join(str(r.get('name') or '房型名称未返回') for r in quote.get('rooms', []))
        stay_note = '房型、税费和取消条款以重新查询为准。' if production else '这是酒店服务的测试数据，不保证对应上方酒店，不计入实际住宿预算；真实房价仍待查询。'
        quote_html = f'''<article class="stay-quote {'test-quote' if not production else ''}"><span class="stay-icon">{icon('stay')}</span><div><span class="pill {'neutral' if production else 'amber'}">{status}</span><h3>{esc(quote['hotel_name'])}</h3><p>{esc(quote['checkin'])} 入住 — {esc(quote['checkout'])} 离店<br>{esc(party_label)}<br>{esc(room_names)}</p><strong>{esc(quote['currency'])} {esc(money(quote['total_for_stay']))}<small>{'整段住宿报价' if production else '整段住宿测试金额'}</small></strong><p class="fine">查询于 {esc(observation_time(stay.get('observed_at')))}<br>{esc(stay_note)}</p></div></article>'''
        stays.append(quote_html if production else '<details class="sample-quote"><summary>查看测试报价示例（不计入实际预算）' + icon('chevron') + '</summary>' + quote_html + '</details>')
        text_lines.extend(['', f'{status}：{quote["hotel_name"]}', f'{quote["checkin"]} → {quote["checkout"]} · {quote["currency"]} {money(quote["total_for_stay"])} · {room_names}', stay_note])
        if production and quote.get("currency") == "CNY" and number(quote.get("total_for_stay")) is not None:
            stay_totals.append(number(quote["total_for_stay"]))
    hotel_empty = f'''<div class="stay-empty"><div class="stay-illustration">{icon('stay')}<span class="small-star">✦</span></div><div><span class="pill amber">住宿待选择</span><h3>好好休息，也是旅行的一部分。</h3><p>{nights} 晚住宿尚无可用报价。选好酒店后，再确认位置、房型与入住安排。</p><a href="#before-you-go">查看出发前的待办 {icon('arrow')}</a></div></div>'''
    hotel_html = ''.join(lodging_cards) + ''.join(stays) if lodging_cards or stays else hotel_empty
    if lodging_cards and not stay_totals:
        hotel_html += '<p class="hotel-rate-gap">指定日期的真实房价与可订房型尚未取得。酒店地点已查到；测试金额仅供示例，不计入实际预算。</p>'
    hotel_cost = '¥' + money(sum(stay_totals, Decimal(0))) + '（已选报价小计）' if stay_totals else '真实房价待查' if lodging_cards or stays else '待选择'
    unverified = any(not a.get("place_ref") for d in itinerary for a in d.get("activities", []))
    plan_note = "景点、开放时间与市内接驳尚待确认，时间线为建议安排。" if unverified else "地点已有查询记录；开放时间、预约与市内接驳仍需出发前确认。"
    if restaurants or lodging_cards:
        plan_note = '已查询的门店、景点与酒店资料见下方；接驳时间为建议，营业、开放与预约仍请出发前复查。'
    if trace.get("live_checks", {}).get("errors") or trace.get("status") != "proposal_submitted":
        plan_note = "这份行程仍待完善，交通或日期安排尚未全部确认，请勿直接用于出行。" + plan_note
    cover_path = ROOT / 'scripts/assets/chengdu-anshun.jpg'
    cover = credit = ''
    if city == "成都" and cover_path.exists():
        encoded = base64.b64encode(cover_path.read_bytes()).decode()
        cover = f'<img class="hero-image" src="data:image/jpeg;base64,{encoded}" alt="成都安顺廊桥与锦江夜色" fetchpriority="high">'
        credit = '<span>封面：安顺廊桥城市印象，非新增行程点 · <a href="https://unsplash.com/photos/ogCzbpkxdK4" target="_blank" rel="noopener">Zain Lee / Unsplash</a></span>'
    if not cover:
        from studio.render import select_cover
        cover = select_cover(city, plan).artwork()
    if not nights:
        hotel_html = '<p class="fine">当日往返，无需安排住宿。</p>'
        hotel_cost = '当日往返'
    meal_reference_text = '≈¥' + money(meal_reference) if meal_count and meal_reference_complete else '逐店查看' if restaurants else '待补充'
    text_lines.extend(['', f'已查询交通费用：¥{money(rail_total)}（{people}人，仅含页面列出的车票）' if has_price else '交通费用尚待确认', f'住宿：{hotel_cost}', f'已列餐食参考：{meal_reference_text}（仅按所选门店人均估算，非订单报价；火车餐另计）', '门票与市内交通费用另计。', plan_note, '车票价格和余票以重新查询为准，行程尚未预订。'])
    values = {
        "TITLE": esc(f'{city} · {task["days"]}日旅行计划'), "CITY": esc(city), "ORIGIN": esc(task["start_city"]),
        "HERO_TITLE": f'{esc(city)} · {task["days"]} 日行程',
        "HERO_SUBTITLE": esc(f'{task["start_city"]} 往返　/　{dates}'),
        "COVER": cover, "CREDIT": credit, "DATES": esc(dates), "DAYS": esc(task['days']), "NIGHTS": str(nights), "PEOPLE": esc(people),
        "DAY_TABS": ''.join(tabs), "DAY_PANELS": ''.join(panels) or '<p class="empty">详细行程还在整理中。</p>',
        "OVERVIEW": ''.join(overview), "TICKETS": ''.join(rail_card(leg, people, city) for leg in all_legs) or '<p class="empty">还没有可用的车票报价。</p>',
        "RAIL_TOTAL": money(rail_total) if has_price else '—', "PER_PERSON": money(rail_total / Decimal(str(people))) if has_price and people else '—',
        "RAIL_STATUS": '往返车票报价' if complete_rail else '已列车票报价小计' if has_price else '车票报价待查询',
        "HOTEL_COST": esc(hotel_cost), "STAYS": hotel_html, "PLAN_NOTE": esc(plan_note),
        "FOOD": food_html, "FOOD_STATUS": f'{len(restaurants)}家餐厅已查资料' if restaurants else '具体门店待确认',
        "MEAL_REFERENCE": esc(meal_reference_text),
        "PLAIN_TEXT": esc('\n'.join(text_lines)), "SAVE_KEY": esc(f'travel-favorite:{task["start_city"]}:{city}:{task["departure_date"]}:{task["days"]}:{people}'),
        "CSS": (TEMPLATES / 'travel-page.css').read_text(), "JS": (TEMPLATES / 'travel-page.js').read_text(),
    }
    template = (TEMPLATES / 'live-report.html').read_text()
    if not nights:
        template = re.sub(r'<label><input type="checkbox" data-check="hotel".*?</label>', '', template)
        template = template.replace("住宿及其他费用仍待补充。", "门票和市内交通另计。")
    # One pass prevents task text containing a placeholder from becoming markup.
    return re.sub(r'__([A-Z_]+)__', lambda match: values.get(match[1], match[0]), template)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', required=True)
    parser.add_argument('--output', default='reports/live-mcp-2026-10-21')
    args = parser.parse_args()
    trace = json.loads((Path(args.run) / 'trajectory.json').read_text())
    receipts = json.loads((Path(args.run) / 'evidence.json').read_text())
    if trace.get('backend') != 'live' or trace.get('training_eligible') is not False:
        parser.error('Only live, non-training artifacts belong in this report')
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'index.html').write_text(render(trace, receipts))
    # Evidence stays alongside the page, without exposing developer details in the UI.
    public = {k: trace[k] for k in ('backend', 'training_eligible', 'task', 'providers', 'status', 'plan', 'live_checks', 'created_at', 'git')}
    (out / 'proposal.json').write_text(json.dumps(public, ensure_ascii=False, indent=2))
    print((out / 'index.html').resolve())


if __name__ == '__main__':
    main()
