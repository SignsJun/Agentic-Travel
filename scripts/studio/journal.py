"""Turn a submitted studio itinerary into a portable, chronological travel journal."""
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import re

from build_live_report import (activity_kind, day_date, driving_references, esc, map_url,
                               money, number, observation_time)
from studio.render import select_cover, stop_photo

HERE = Path(__file__).parent
MEALS = {"breakfast": "早餐", "lunch": "午饭", "dinner": "晚饭"}


def clean_name(name):
    return re.sub(r"[（(][^()（）]*(?:待核实|POI|留缓冲|未查询|提前约|待确认|约\d)[^()（）]*[）)]", "", name).strip()


def duration(start, end):
    delta = datetime.strptime(end, "%H:%M") - datetime.strptime(start, "%H:%M")
    hours, mins = divmod(int(delta.total_seconds() // 60), 60)
    return (f"{hours} 小时" if hours else "") + (f"{mins} 分钟" if mins else "")


def heading(day):
    stops = [clean_name(a["name"]) for a in day["activities"] if a.get("activity_type") in ("walk", "sightseeing")]
    if stops and stops[0] == "拙政园" and any("平江路" in x for x in stops[1:]):
        return "逛完拙政园，沿平江路慢慢走"
    if stops:
        return " · ".join(stops[:2])
    if day["rail_legs"]:
        return "坐车去" + day["rail_legs"][0]["data"]["to_station"]
    return "今天的安排"


def heading_info(plan):
    """Short differentiators for saved trips with similar dates and destinations."""
    days = plan["itinerary"]
    if not days:
        return {}
    outbound = next((l["data"]["start_time"] for d in days for l in d["rail_legs"]), "")
    lunch = next((a["start_time"] for a in days[0]["activities"] if a.get("activity_type") == "lunch"), "")
    return {"caption": heading(days[0]), "timing": " · ".join(
        text for text in [outbound and outbound + " 出发", lunch and lunch + " 午饭"] if text)}


def place_details(evidence, label):
    poi = evidence.get("data", {})
    if not poi:
        return ""
    url = map_url(poi)
    link = f'<a target="_blank" rel="noopener" href="{esc(url)}">在高德地图打开</a>' if url else ""
    rows = [(label, poi.get("name")), ("地址", poi.get("address")),
            ("营业时间" if label == "餐厅" else "开放时间", poi.get("opentime2") or poi.get("open_time")), ("电话", poi.get("tel"))]
    facts = "".join(f"<dt>{key}</dt><dd>{esc(value)}</dd>" for key, value in rows if value)
    return f"""<details><summary>{'地址与营业时间' if label == '餐厅' else '地点详情'}</summary>
    <dl>{facts}</dl>{link}<small>高德地图 · {esc(observation_time(evidence.get('observed_at')))}</small></details>"""


def stop_copy(a, city):
    kind = a.get("activity_type")
    name = clean_name(a["name"])
    length = duration(a["start_time"], a["end_time"])
    note = a.get("traveler_note", "").strip()
    if kind == "transfer":
        if "候车" in name or "进站" in name:
            return name, f"留了 {length} 过安检、找检票口。"
        return name, note
    if kind in MEALS:
        short = re.split("[·(（]", name)[0]
        title = f"{MEALS[kind]}去{short}"
        if note:
            return title, note
        if city == "苏州" and "苏帮菜" in name:
            return title, "想尝尝苏帮菜，可以点一道浓油赤酱的热菜，再配一碟清炒时蔬。"
        return title, f"这顿留了 {length}，算上等位的时间。"
    if note and kind in {"sightseeing", "walk"}:
        return name, note
    if city == "苏州" and name == "拙政园":
        return "逛拙政园", "进园后不必急着找下一个景。沿着池边的长廊走一段，回头看看，刚才走过的亭子又换了个样子。"
    if city == "苏州" and "平江路" in name:
        return "沿平江路走走", "顺着河走，碰见喜欢的小桥就拐进巷子看看。脚酸了，找个临水的位置坐一会儿。"
    if kind in ("check_in", "check_out"):
        return ("入住" if kind == "check_in" else "退房") + " · " + name, note
    return name, note


def row(start, end, title, note, extra="", style="", badge=""):
    return f"""<li class="{style}"><time>{esc(start)}<span>{esc(end)}</span></time>
    <div class="stop"><h3>{esc(title)}{'<em>'+esc(badge)+'</em>' if badge else ''}</h3>
    {'<p>'+esc(note)+'</p>' if note else ''}{extra}</div></li>"""


def train(leg, people):
    d, seat = leg["data"], leg["seat"]
    start, end = d["start_time"], d["arrive_time"]
    if d["arrive_date"] != d["start_date"]:
        end = day_date(d["arrive_date"])[0] + " " + end
    origin, dest = d["from_station"], d["to_station"]
    title = f"{origin} 至 {dest}"
    price = number(seat.get("price"))
    fare = f" · 每人 ¥{money(price)}" if price is not None else ""
    note = f"{d['start_train_code']}　{seat['seat_name']}{fare}"
    total = number(leg.get("quoted_total"))
    subtotal = f"{people} 人合计 ¥{money(total)}。" if total is not None else ""
    extra = f"""<details><summary>车票详情</summary><p>{esc(d['start_date'])} 出发，{esc(d['arrive_date'])} 抵达。{subtotal}</p>
    <small>查询于 {esc(observation_time(leg.get('observed_at')))}，余票和价格以购票时为准。</small></details>"""
    return row(start, end, title, note, extra, "train"), f"{start}–{end} {title} {note}"


def render(trace, receipts):
    task, plan = trace["task"], trace["plan"]
    city, origin = task["target_city"], task["start_city"]
    cover = select_cover(city, plan)
    count, people = task["days"], task["people_number"]
    start, end = date.fromisoformat(task["departure_date"]), date.fromisoformat(task["return_date"])
    dates = f"{start.year} 年 {start.month} 月 {start.day} 日"
    if start != end:
        dates += " 至 " + (f"{end.year} 年 " if start.year != end.year else "") + f"{end.month} 月 {end.day} 日"
    title = city + ("一日游" if count == 1 else f" {count} 日游")
    lines = [title, f"{dates}　{origin}出发 · {people} 人"]
    sections, anchors, fares, meals = [], [], [], []
    for day in plan["itinerary"]:
        label, weekday = day_date(day["date"])
        index = day["day"]
        anchors.append(f'<a href="#day-{index}">{label}</a>')
        name = heading(day)
        lines.extend(["", f"{label} {weekday}　{name}"])
        entries = []
        for leg in day["rail_legs"]:
            fares.append(number(leg.get("quoted_total")))
            entries.append((leg["data"]["start_time"], *train(leg, people)))
        for a in day["activities"]:
            kind = a.get("activity_type")
            start_time, end_time = a["start_time"], a["end_time"]
            place = a.get("evidence") or {}
            poi = place.get("data", {})
            caption, note = stop_copy(a, city)
            tag = ""
            category = activity_kind(a["name"], a)[0]
            if category == "meal":
                cost = number(poi.get("cost"))
                if cost:
                    meals.append(cost * people)
                    tag = f"约 ¥{money(cost)} / 人"
                else:
                    meals.append(None)
            if not place and kind != "transfer":
                tag = "建议路线，地点待确认"
            extra = place_details(place, {"meal": "餐厅", "stay": "酒店"}.get(category, "地点"))
            style = "transfer" if kind == "transfer" else category
            html = row(start_time, end_time, caption, note, stop_photo(a, cover) + extra, style, tag)
            detail = "　".join(str(v) for v in (poi.get("address"), poi.get("opentime2") or poi.get("open_time")) if v)
            entries.append((start_time, html, f"{start_time}–{end_time} {clean_name(a['name'])}　{tag} {detail} {note}"))
        entries.sort(key=lambda e: e[0])
        lines.extend(item[2] for item in entries)
        routes = []
        for r in driving_references(receipts, day["activities"]):
            description = f"{r['origin']} 至 {r['destination']}，驾车约 {r['minutes']} 分钟（{r['kilometers']} 公里）"
            lines.append(description)
            routes.append(f"<p>{esc(description)}</p>")
        route_note = '<details><summary>沿途车程</summary>' + ''.join(routes) + '</details>' if routes else ''
        sections.append(f"""<section id="day-{index}"><div class="date">{label}　{weekday}</div>
        <h2>{esc(name)}</h2><ol>{''.join(item[1] for item in entries)}</ol>{route_note}</section>""")
    stays = []
    for place in plan.get("lodging_places", []):
        hotel = place["data"]
        nights = f"{day_date(place['checkin'])[0]}入住，{day_date(place['checkout'])[0]}退房"
        lines.append(f"{hotel['name']} {nights} {hotel.get('address', '')}")
        stays.append(f"<h3>{esc(hotel['name'])}</h3><p>{nights}</p>{place_details(place, '酒店')}")
    if count > 1:
        note = "还要确认房价和空房。" if stays else "这次的住处还没选好。"
        sections.append(f'<section><h2>住在哪里</h2>{"".join(stays)}<p>{note}</p></section>')
        lines.append(note)
    costs = []
    for label, amounts in [("往返车票", fares), ("餐费估算", meals)]:
        if not amounts:
            continue
        value = "待确认" if None in amounts else "¥" + money(sum(amounts, Decimal(0)))
        costs.append(f"<div><span>{label}</span><b>{value}</b></div>")
        lines.append(f"{people} 人{label} {value}")
    caveat = "餐费按所列门店的人均消费估算，" if meals else ""
    caveat += ("住宿、" if count > 1 else "") + "门票和市内交通另计。"
    reminder = "车票和行程尚未预订。出发前记得复查余票、开放时间和预约要求，路上多留一点时间。"
    lines.extend([caveat, reminder])
    nav = f'<nav aria-label="按日期查看">{"".join(anchors)}</nav>' if count > 1 else ""
    css = (HERE / "journal.css").read_text()
    js = (HERE / "journal.js").read_text()
    key = esc(f"travel-favorite:{origin}:{city}:{start}:{count}:{people}")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta name="referrer" content="no-referrer">
    <title>{esc(title)} · 寻游</title><style>{css}</style></head>
    <body data-save-key="{key}"><main>
    <div class="mast"><b>寻游 <span>WANDER WELL</span></b><button class="print">打印 / 保存 PDF</button></div>
    <header class="{'landscape' if cover.photo or cover.image in ('postcards', 'jiangnan') else 'panorama'}">{cover.artwork()}
    <div class="letter"><div class="origin">{esc(origin)}出发　·　{people} 人同行</div>
    <h1>{esc(title)}</h1><p>{dates}</p></div></header>
    <article>{nav}{''.join(sections)}
    <section class="cost"><h2>{people} 人花费</h2>{''.join(costs)}<p>{caveat}</p></section>
    <section class="todo"><h2>出发前</h2><p>{reminder}</p>
    {''.join(f'<label><input type="checkbox" data-check="{k}">{v}</label>' for k,v in [('tickets','买好往返车票'),('sights','确认景点预约'),('hotel','确认住宿'),('packing','带好证件，看看天气')] if count > 1 or k != 'hotel')}
    </section>
    <footer><button class="save" aria-pressed="false">收藏行程</button><button class="text">保存文字版</button>
    <button class="print">打印 / 保存 PDF</button></footer><p role="status"></p>
    </article></main><textarea hidden>{esc(chr(10).join(lines))}</textarea>
    <script>{js}</script></body></html>"""
