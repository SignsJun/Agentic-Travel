"""Choose travel artwork from the destination and the submitted sightseeing stops."""
import base64
from dataclasses import dataclass, replace
from html import escape
from pathlib import Path
import re

ASSETS = Path(__file__).resolve().parents[1] / "assets"


@dataclass(frozen=True)
class Cover:
    image: str
    position: str = "83% 50%"
    panel: int | None = None
    photo: str = ""

    @property
    def url(self):
        return f"/covers/{self.image}.jpg"

    def thumbnail(self):
        return dict(url=self.url, position=self.position, sheet=self.panel is not None, photo=self.photo)

    def artwork(self):
        data = base64.b64encode((ASSETS / (self.image + ".jpg")).read_bytes()).decode()
        style = "width:100%" if self.panel is None else f"width:301%;left:-{self.panel * 100.5}%"
        layer = (f'<div style="position:absolute;inset:0;background:center/cover url({self.photo})"></div>'
                 if self.photo else "")
        return f'<div class="art"><img style="{style}" alt="" src="data:image/jpeg;base64,{data}">{layer}</div>'


COVERS = {
    "成都": Cover("postcards", "0% 65%", 0),
    "大理": Cover("postcards", "100% 40%", 2),
    "苏州": Cover("suzhou"),
    "桂山水": Cover("guangxi"),
    "海岸": Cover("coast", "76% 50%"),
    "城楼": Cover("oldtown"),
    "江南": Cover("jiangnan"),
    "高铁": Cover("rail", "75% 50%"),
}
# Whole destination names only. In particular 北海公园 in Beijing isn't 北海市.
DESTINATIONS = {
    "成都": "成都",
    "大理": "大理 大理白族自治州",
    "苏州": "苏州 昆山 同里 周庄 乌镇 西塘",
    "海岸": "北海 防城港 东兴 钦州 涠洲岛 厦门 三亚 海南 海口 万宁 陵水 文昌 珠海 汕头 南澳岛",
    "桂山水": "广西 柳州 桂林 阳朔 兴坪 龙胜 南宁 河池 崇左 百色 来宾 贵港 贺州 梧州 玉林",
    "城楼": "北京 西安 洛阳 开封 平遥 大同 南京 朔州 襄阳 荆州 代县 正定",
    "江南": "杭州 扬州 绍兴 无锡 湖州 嘉兴 镇江",
}
BY_CITY = {city: key for key, names in DESTINATIONS.items() for city in names.split()}
LANDMARKS = {
    "海岸": ("涠洲岛", "北海银滩", "鼓浪屿", "亚龙湾", "蜈支洲岛", "大梅沙", "巽寮湾"),
    "桂山水": ("漓江", "遇龙河", "阳朔十里画廊", "桂林山水", "柳江夜游", "象鼻山", "德天瀑布"),
    "城楼": ("古城墙", "故宫博物院", "雁门关", "嘉峪关关城"),
    "江南": ("杭州西湖", "瘦西湖", "太湖鼋头渚"),
}


def select_cover(city, plan=None):
    name = city.strip().replace("广西壮族自治区", "广西")
    name = re.sub(r"^(?:广西|[\u4e00-\u9fff]{2,3}省)(?=..)", "", name)
    if name not in BY_CITY:
        name = re.sub(r"[省市县]$", "", name)
    photo = ""
    for day in (plan or {}).get("itinerary", []):
        for stop in day.get("activities", day.get("stops", [])):
            if stop.get("activity_type", stop.get("kind")) not in {"sightseeing", "walk", "游览", "散步"}:
                continue
            poi = (stop.get("evidence") or {}).get("data") or {}
            photo = photo or photo_url(stop)
            label = poi.get("name") or stop.get("name", "")
            for key, words in LANDMARKS.items():
                if any(word in label for word in words):
                    return COVERS[key]
    if name in BY_CITY:
        return COVERS[BY_CITY[name]]
    return replace(COVERS["高铁"], photo=photo)


def photo_url(activity):
    """Only display public POI photos, never arbitrary user URLs or API query strings."""
    if activity.get("activity_type") not in {"sightseeing", "walk"}:
        return ""
    poi = (activity.get("evidence") or {}).get("data") or {}
    url = poi.get("photo")
    if isinstance(url, str) and re.fullmatch(
        r"https?://(?:store\.is\.autonavi\.com/showpic|aos-comment\.amap\.com)/[a-zA-Z0-9_./%-]+", url
    ):
        return url.replace("http://", "https://", 1)
    return ""


def stop_photo(activity, cover):
    url = photo_url(activity)
    if not url or url == cover.photo:
        return ""
    name = activity["evidence"]["data"].get("name") or activity["name"]
    return (f'<img class="place-photo" loading="lazy" referrerpolicy="no-referrer" '
            f'src="{escape(url)}" alt="{escape(name)} · 图片来自高德地图">')
