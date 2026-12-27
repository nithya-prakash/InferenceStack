"""Runs the locust load test at several user counts and prints one table.

Each user class gets a 10 s warm-up, then one timed run per user count. Around each timed run the
gateway's request_log rows are counted, to check that every request was logged under load.

    ./scripts/init-env.sh
    docker compose -f docker-compose.yml -f benchmarks/compose.load.yml up -d --build --wait postgres engine gateway
    set -a; . ./.env; set +a
    python benchmarks/run_load.py --users 1 4 16 32 --seconds 60
"""

import argparse
import csv
import json
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose", "-f", "docker-compose.yml", "-f", "benchmarks/compose.load.yml"]


def log_rows() -> int:
    sql = "select count(*) from request_log"
    out = subprocess.run(
        [*COMPOSE, "exec", "-T", "postgres", "psql", "-U", "inferencestack", "-d", "inferencestack",
         "-tAc", sql], cwd=ROOT, check=True, capture_output=True, text=True)
    return int(out.stdout.strip())


def run_locust(user: str, users: int, seconds: int, host: str, prefix: str) -> dict:
    subprocess.run(
        [sys.executable, "-m", "locust", "-f", str(ROOT / "benchmarks/locustfile.py"), "--headless",
         "-H", host, "-u", str(users), "-r", str(users), "-t", f"{seconds}s", "--stop-timeout", "10",
         "--csv", prefix, "--only-summary", "--loglevel", "WARNING", user],
        cwd=ROOT, check=False, capture_output=True)  # locust exits 1 when any request failed
    with open(f"{prefix}_stats.csv") as f:
        total = next(r for r in csv.DictReader(f) if r["Name"] == "Aggregated")
    with open(f"{prefix}_failures.csv") as f:
        failures = {r["Error"]: int(r["Occurrences"]) for r in csv.DictReader(f)}
    return {
        "requests": int(total["Request Count"]),
        "failures": int(total["Failure Count"]),
        "failures_by_error": failures,
        "rps": round(float(total["Requests/s"]), 1),
        "p50_ms": float(total["50%"]),
        "p95_ms": float(total["95%"]),
        "p99_ms": float(total["99%"]),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, nargs="+", default=[1, 4, 16, 32])
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--classes", nargs="+", default=["CachedUser", "UncachedUser"])
    ap.add_argument("--host", default="http://localhost:8080")
    args = ap.parse_args()

    runs = []
    with tempfile.TemporaryDirectory() as tmp:
        for user in args.classes:
            run_locust(user, 4, 10, args.host, f"{tmp}/warmup")  # warm caches, JIT and connections
            for n in args.users:
                before = log_rows()
                result = run_locust(user, n, args.seconds, args.host, f"{tmp}/{user}_{n}")
                time.sleep(2)
                result.update(user_class=user, users=n, logged=log_rows() - before)
                runs.append(result)
                print(f"{user} x{n}: {result['rps']} req/s, p95 {result['p95_ms']} ms, "
                      f"{result['failures']} failed, {result['logged']}/{result['requests']} logged",
                      flush=True)

    out = ROOT / "benchmarks/results" / f"load_{datetime.now(UTC):%Y%m%dT%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"seconds": args.seconds, "host": args.host, "runs": runs}, indent=2))
    print("\n| Scenario | Users | Requests/s | p50 / p95 / p99 (ms) | Failed | Logged |")
    print("|---|---|---|---|---|---|")
    for r in runs:
        print(f"| {r['user_class']} | {r['users']} | {r['rps']} | {r['p50_ms']:g} / {r['p95_ms']:g} / "
              f"{r['p99_ms']:g} | {r['failures']} | {r['logged']}/{r['requests']} |")
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
