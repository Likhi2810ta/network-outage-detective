"""
cli.py — run the detective from a terminal, no browser needed.

    python cli.py                 one diagnosis
    python cli.py --speed         also measure download speed
    python cli.py --watch 60      keep checking every 60 s (Ctrl+C to stop)
    python cli.py --json          machine-readable output

Exit code: 0 healthy, 1 degraded, 2 outage.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

import diagnostics
import history

EXIT_CODES = {"none": 0, "degraded": 1}


def format_result(result: dict) -> str:
    lines = [f"[{result['checked_at']}] {result['verdict_detail']}"]
    for stage in result["stages"]:
        latency = f"{stage['latency_ms']} ms" if stage["latency_ms"] is not None else ""
        lines.append(f"  {stage['label']:<18} {stage['status'].upper():<9} {latency}".rstrip())
    lines.extend(f"  -> {tip}" for tip in result["suggestions"])
    if "speed" in result:
        speed = result["speed"]
        lines.append(f"  Download speed     {speed['mbps']} Mbps" if speed["ok"] else "  Speed test failed")
    # An older Windows console may not be able to print an em dash.
    return "\n".join(lines).replace("—", "-")


def run_once(args: argparse.Namespace) -> int:
    result = diagnostics.run_diagnosis()
    if not args.no_save:
        history.save(result)
    if args.speed:
        result["speed"] = diagnostics.check_speed()
    print(json.dumps(result) if args.json else format_result(result), flush=True)
    return EXIT_CODES.get(result["verdict_stage"], 2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Find which link in your connection is broken.")
    parser.add_argument("--watch", type=int, metavar="SECONDS", help="repeat every SECONDS (minimum 5)")
    parser.add_argument("--speed", action="store_true", help="also measure download speed")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--no-save", action="store_true", help="do not record in history")
    args = parser.parse_args(argv)
    if args.watch is not None and args.watch < 5:
        parser.error("--watch must be at least 5 seconds")

    try:
        code = run_once(args)
        while args.watch:
            time.sleep(args.watch)
            code = run_once(args)
    except KeyboardInterrupt:
        return 130
    return code


if __name__ == "__main__":
    sys.exit(main())
