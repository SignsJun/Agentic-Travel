import argparse
import asyncio
from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from travel_agent.client import ModelConfig, local_config
from travel_agent.live.mcp_client import LiveMCP
from travel_agent.live.runner import query_rail, run_plan, write_json
from travel_agent.serialization import dumps
from travel_agent.upstream import ROOT


async def execute(args):
    output = Path(args.output) if args.output else ROOT / "artifacts/live" / (args.mode + "-" + datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d-%H%M%S"))
    config = json.loads(Path(args.config).read_text())
    async with LiveMCP(config, output / "mcp") as mcp:
        if args.mode == "probe":
            result = {"backend": "live", "providers": mcp.status, "tools": mcp.schemas()}
            write_json(output / "providers.json", result)
            print(dumps(mcp.status, pretty=True))
        else:
            task = {"uid": "live-" + args.date + "-" + args.from_city + "-" + args.to_city,
                    "start_city": args.from_city, "target_city": args.to_city, "departure_date": args.date,
                    "days": args.days, "people_number": args.people, "nature_language": args.request}
            task.update(hotel_occupancies=json.loads(args.hotel_occupancies) if args.hotel_occupancies else None,
                        guest_nationality=args.guest_nationality, hotel_currency=args.hotel_currency)
            if args.mode == "query":
                result = await query_rail(mcp, task, output)
                print(dumps({"backend": "live", "providers": mcp.status, "train_candidates": len(result["evidence"])}, pretty=True))
            else:
                local = local_config()
                model = ModelConfig(model=args.model or local.get("DEEPSEEK_MODEL", "deepseek-flash"),
                                    base_url=local.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"))
                result = await run_plan(mcp, task, output, config=model, max_steps=args.max_steps)
                print(dumps({k: result[k] for k in ("backend", "status", "live_checks", "usage")}, pretty=True))
        print("Artifacts: " + str(output.resolve()))
        if mcp.status.get("rail", {}).get("status") != "connected" or result.get("status") in {"infrastructure_error", "max_steps", "context_budget_exhausted", "draft_only", "queries_incomplete"}:
            return 2
        return 0


def main():
    parser = argparse.ArgumentParser(description="External MCP travel prototype; sandbox training CLI remains travel-agent")
    parser.add_argument("mode", choices=["probe", "query", "plan"])
    parser.add_argument("--config", default=str(ROOT / "config/live-mcp.json"))
    parser.add_argument("--output")
    parser.add_argument("--from-city", default="南京")
    parser.add_argument("--to-city", default="成都")
    parser.add_argument("--date", help="Explicit departure YYYY-MM-DD; last trip day is the return departure date")
    parser.add_argument("--days", type=int, default=3)
    parser.add_argument("--people", type=int, default=2)
    parser.add_argument("--hotel-occupancies", help='Explicit room allocation, e.g. [{"adults":2}] (child ages optional)')
    parser.add_argument("--guest-nationality", help="Explicit ISO alpha-2 code, required for dated hotel quotes")
    parser.add_argument("--hotel-currency", default="CNY")
    parser.add_argument("--request", default="优先动车高铁，安排当地热门景点和三餐；完整游览日尽量四个景点，乘车日合理取舍。")
    parser.add_argument("--model")
    parser.add_argument("--max-steps", type=int, default=35)
    args = parser.parse_args()
    if args.mode != "probe" and not args.date:
        parser.error("query/plan requires --date YYYY-MM-DD")
    if not 1 <= args.max_steps <= 100:
        parser.error("max-steps must be 1..100")
    raise SystemExit(asyncio.run(execute(args)))


if __name__ == "__main__":
    main()
