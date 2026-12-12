"""Run the local Wander Well trip planner from the repository checkout."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import threading
import webbrowser
from urllib.request import urlopen
from urllib.parse import urlsplit, quote
from uuid import uuid4

from studio.journal import heading_info, render
from studio.planner import Notice, extract_request, plan_trip
from studio.render import ASSETS, COVERS, select_cover
from travel_agent.live.runner import write_json
from travel_agent.upstream import ROOT

WEB = Path(__file__).parent / "studio"
JOBS = ROOT / "artifacts/studio"
POOL = ThreadPoolExecutor(max_workers=2)
SLOTS = threading.BoundedSemaphore(4)
ACTIVE = set()
ID = r"[0-9a-f]{32}"
FILES = {"/": WEB / "index.html", "/style.css": WEB / "style.css", "/app.js": WEB / "app.js",
         **{c.url: ASSETS / (c.image + ".jpg") for c in COVERS.values()},
         "/landscape.jpg": ASSETS / "jiangnan.jpg", "/postcards.jpg": ASSETS / "postcards.jpg",
         "/live-mcp-2026-10-21/index.html": ROOT / "reports/live-mcp-2026-10-21/index.html"}
MIME = {".html": "text/html; charset=utf-8", ".jpg": "image/jpeg", ".js": "text/javascript", ".css": "text/css"}


def read(path):
    return json.loads(path.read_text())


def validate(data):
    if not isinstance(data, dict) or not isinstance(data.get("prompt"), str) or not 1 <= len(data["prompt"].strip()) <= 1800:
        raise Notice("请写下旅行想法，最多 1800 字。")
    people = data.get("people")
    if people is not None and (type(people) is not int or not 1 <= people <= 20):
        raise Notice("同行人数应在 1 到 20 之间。")
    when = data.get("date")
    if when and date.fromisoformat(when).isoformat() != when:
        raise Notice("请检查出发日期。")
    parent = data.get("parent")
    if parent and (not re.fullmatch(ID, parent) or not (JOBS / parent / "index.html").exists()):
        raise Notice("没有找到原行程，请新建一份。")
    return dict(prompt=data["prompt"].strip(), live=True, date=when, people=people, parent=parent)


def details(folder):
    item = read(folder / "status.json")
    if item["state"] == "ready":
        plan = {}
        if item["options"]["live"] and (folder / "plan.json").is_file():
            plan = read(folder / "plan.json")
            item.update(heading_info(plan))
        elif (folder / "context.json").is_file():
            plan = read(folder / "context.json")["plan"]
            days = plan.get("itinerary", [])
            if days:
                item["caption"] = days[0]["title"]
        item["cover"] = select_cover(item["city"], plan).thumbnail()
    if item["state"] == "running":
        if folder.name not in ACTIVE:
            item.update(state="error", message="上次规划已中断，请重新生成。")
        elif (folder / "plan.json").exists():
            days = read(folder / "plan.json")["itinerary"]
            if days:
                item["message"] = f"已排好 {len(days)} 天，正在检查时间衔接。"
    return item


def generate(folder, options):
    item = read(folder / "status.json")
    try:
        parent = JOBS / options["parent"] if options["parent"] else None
        previous = read(parent / "context.json") if parent else None
        plan = extract_request(options, previous)
        item.update(city=plan["city"], days=plan["days"], people=plan["people"], departure=plan["departure"],
                    message=f"正在核对往返{plan['city']}的高铁和当地地点，稍后可在「我的行程」查看。")
        write_json(folder / "status.json", item)
        trace, receipts = asyncio.run(plan_trip(plan, folder, options["prompt"], parent))
        page = render(trace, receipts)
        context = {"request": options["prompt"], "plan": plan,
                   "days": [[(a["start_time"], a["name"]) for a in day["activities"]]
                            for day in trace["plan"]["itinerary"]]}
        write_json(folder / "context.json", context)
        (folder / "index.tmp").write_text(page)
        (folder / "index.tmp").replace(folder / "index.html")
        item.update(state="ready", message="行程已生成")
    except Notice as exc:
        item.update(state="error", message=str(exc))
    except (Exception, asyncio.CancelledError) as exc:
        # Never send provider errors (which can include keyed URLs) to the browser.
        print("Planner failed:", type(exc).__name__, flush=True)
        item.update(state="error", message="暂时无法完成规划，请检查网络和本机服务配置后重试。")
    finally:
        try:
            write_json(folder / "status.json", item)
        finally:
            ACTIVE.discard(folder.name)
            SLOTS.release()


class Handler(BaseHTTPRequestHandler):
    def respond(self, data, mime="application/json; charset=utf-8", status=200, filename=None):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store" if mime != "image/jpeg" else "private, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")
        if filename:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename, safe=""))
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"} and self.headers.get("Origin") in (None, f"http://{host}")

    def do_GET(self):
        if not self.local():
            return self.send_error(403)
        path = urlsplit(self.path).path
        if path in FILES and FILES[path].is_file():
            return self.respond(FILES[path].read_bytes(), MIME[FILES[path].suffix])
        if path == "/api/trips":
            history = sorted(JOBS.glob("*/status.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            return self.respond([details(p.parent) for p in history if re.fullmatch(ID, p.parent.name)])
        match = re.fullmatch(rf"/trips/({ID})/(status|view|download)", path)
        if match:
            folder = JOBS / match[1]
            if (folder / "status.json").exists():
                item = details(folder)
                if match[2] == "status":
                    return self.respond(item)
                if item["state"] == "ready":
                    name = item["city"] + "旅行计划.html" if match[2] == "download" else None
                    return self.respond((folder / "index.html").read_bytes(), MIME[".html"], filename=name)
        self.respond({"message": "找不到这份行程。"}, status=404)

    def do_POST(self):
        if not self.local() or self.headers.get_content_type() != "application/json":
            return self.send_error(403)
        if self.path != "/api/trips":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 16384:
                raise Notice("请缩短旅行描述。")
            options = validate(json.loads(self.rfile.read(size)))
        except Notice as exc:
            return self.respond({"message": str(exc)}, status=400)
        except (TypeError, ValueError):
            return self.respond({"message": "请检查日期和旅行信息。"}, status=400)
        if not SLOTS.acquire(blocking=False):
            return self.respond({"message": "还有几份行程在排，请稍后重试。"}, status=429)
        folder = JOBS / uuid4().hex
        item = {"id": folder.name, "options": options, "state": "running", "message": "正在整理出行条件…"}
        ACTIVE.add(folder.name)
        write_json(folder / "status.json", item)
        POOL.submit(generate, folder, options)
        self.respond(item, status=202)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--open", action="store_true", help="Open the planner in the default browser")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}/"
    if args.open:
        try:
            with urlopen(url, timeout=2) as response:
                if "寻游 · 旅行手记".encode() in response.read(1024):
                    webbrowser.open(url)
                    raise SystemExit
        except OSError:
            pass
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        print(f"寻游 http://127.0.0.1:{server.server_port}/", flush=True)
        if args.open:
            webbrowser.open(url)
        server.serve_forever()
