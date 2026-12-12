import argparse
from datetime import datetime
from pathlib import Path

from travel_agent.client import ModelConfig, local_config
from travel_agent.rollout import run_batch
from travel_agent.serialization import dumps
from travel_agent.tasks import load_tasks
from travel_agent.upstream import ROOT


def main():
    parser = argparse.ArgumentParser(description="Run an observation-driven WorldEnv agent")
    parser.add_argument("--tasks", default=str(ROOT / "data/demo/tasks.jsonl"))
    parser.add_argument("--uid")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--output")
    parser.add_argument("--model")
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--samples", type=int, default=1, help="Independent episode samples per task, for RL group diagnostics")
    parser.add_argument("--max-steps", type=int, default=60)
    args = parser.parse_args()
    if min(args.workers, args.samples, args.max_steps) < 1 or args.limit < 0:
        parser.error("workers, samples and max-steps must be positive; limit nonnegative")
    tasks = load_tasks(args.tasks)
    if args.uid:
        tasks = [task for task in tasks if task["uid"] == args.uid]
    if args.limit:
        tasks = tasks[:args.limit]
    if not tasks:
        parser.error("No matching tasks")
    local = local_config()
    config = ModelConfig(model=args.model or local.get("DEEPSEEK_MODEL", "deepseek-flash"),
                         base_url=local.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
                         temperature=args.temperature)
    output = Path(args.output) if args.output else ROOT / "artifacts" / datetime.now().strftime("run-%Y%m%d-%H%M%S")
    summary = run_batch(tasks, output, config=config, max_steps=args.max_steps,
                        workers=args.workers, samples_per_task=args.samples)
    print(dumps(summary, pretty=True))
    print("Artifacts: " + str(output.resolve()))
    if summary["infrastructure_invalid"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
