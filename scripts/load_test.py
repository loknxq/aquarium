#!/usr/bin/env python3
"""Repeatable HTTP load check of a separately started Aquarium Monitor server.

Read-only by default. --allow-write creates a uniquely named synthetic user and
one aquarium, seeds 30 measurements, tests authenticated read endpoints, and
removes only that aquarium. The synthetic user remains for the operator to
remove from a disposable test database. No passwords or cookies are recorded.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from importlib.metadata import version
import json
import math
from pathlib import Path
import platform
import secrets
import statistics
import sys
import time
from urllib.parse import urlsplit

import httpx


def parse_levels(value: str) -> list[tuple[int, int]]:
    try:
        levels = [tuple(map(int, part.split(":"))) for part in value.split(",")]
        if any(len(level) != 2 or not 1 <= level[0] <= 100 or not 1 <= level[1] <= 100000 for level in levels):
            raise ValueError
        if not 1 <= len(levels) <= 10:
            raise ValueError
        return levels
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("Use concurrency:requests, e.g. 1:100,10:300,30:600") from None


def percentile(values: list[float], quantile: float) -> float:
    ordered = sorted(values)
    return round(ordered[math.ceil(quantile * len(ordered)) - 1], 3)


def latency_summary(values: list[float]) -> dict:
    return {
        "mean_ms": round(statistics.mean(values), 3),
        "median_ms": round(statistics.median(values), 3),
        "p95_ms": percentile(values, 0.95),
        "p99_ms": percentile(values, 0.99),
        "max_ms": round(max(values), 3),
    }


async def protected_write(client: httpx.AsyncClient, method: str, path: str, data=None) -> httpx.Response:
    csrf = await client.get("/api/csrf")
    csrf.raise_for_status()
    token = csrf.json()["csrf_token"]
    return await client.request(method, path, data=data, headers={"X-CSRF-Token": token})


async def seed_test_data(client: httpx.AsyncClient, metadata: dict) -> int:
    username = "load_" + secrets.token_hex(8)
    password = secrets.token_urlsafe(24)
    register = await protected_write(
        client, "POST", "/api/register", {"username": username, "password": password}
    )
    register.raise_for_status()
    metadata["synthetic_username"] = username
    metadata["synthetic_user_retained"] = True
    parameters = await client.get("/api/parameters")
    parameters.raise_for_status()
    selected = [p for p in parameters.json() if p["name"] in {"temperature", "ph", "ammonia"}]
    if len(selected) != 3:
        raise RuntimeError("Start the application normally to initialize the parameter catalogue")
    created = await protected_write(
        client, "POST", "/api/aquariums",
        {
            "name": "Disposable load test aquarium",
            "inhabitants": "tropical_fish",
            "parameters": [p["id"] for p in selected],
        },
    )
    created.raise_for_status()
    aquarium_id = created.json()["id"]
    metadata["synthetic_aquarium_id"] = aquarium_id
    for day in range(10):
        response = await protected_write(
            client, "POST", f"/api/aquariums/{aquarium_id}/measurements",
            {
                "date_str": (date.today() - timedelta(days=day)).isoformat(),
                "values": json.dumps({"temperature": 26 + day / 10, "ph": 7.1, "ammonia": 0.1}),
            },
        )
        response.raise_for_status()
    metadata["measurement_rows_seeded"] = 30
    return aquarium_id


async def run_level(client: httpx.AsyncClient, paths: list[str], concurrency: int, requests: int) -> dict:
    sequence = iter(range(requests))
    latencies = []
    statuses = Counter()
    endpoint_times = defaultdict(list)
    endpoint_errors = Counter()
    errors = []

    async def worker():
        for index in sequence:
            path = paths[index % len(paths)]
            started = time.perf_counter()
            try:
                response = await client.get(path)
                code = str(response.status_code)
                failed = response.status_code != 200
                error_kind = None
            except httpx.HTTPError as error:
                code = type(error).__name__
                failed = True
                error_kind = code
            elapsed_ms = (time.perf_counter() - started) * 1000
            latencies.append(elapsed_ms)
            statuses[code] += 1
            endpoint_times[path].append(elapsed_ms)
            if failed:
                endpoint_errors[path] += 1
                if len(errors) < 10:
                    errors.append({"path": path, "status_or_error": error_kind or code})

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(min(concurrency, requests))))
    duration = time.perf_counter() - started
    failed_total = sum(endpoint_errors.values())
    return {
        "concurrency": concurrency,
        "requests": requests,
        "duration_seconds": round(duration, 6),
        "requests_per_second": round(requests / duration, 3),
        **latency_summary(latencies),
        "errors": failed_total,
        "error_rate_percent": round(failed_total / requests * 100, 4),
        "statuses": dict(statuses),
        "error_examples": errors,
        "endpoints": {
            path: {"requests": len(values), "errors": endpoint_errors[path], **latency_summary(values)}
            for path, values in endpoint_times.items()
        },
    }


async def run(args) -> dict:
    report = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "base_url": args.base_url,
        "transport": "real HTTP using httpx.AsyncClient",
        "workload": "authenticated mixed reads" if args.allow_write else "public page and readiness probe",
        "method": "closed workload; fixed request count; latency excludes seed and warmup; nearest-rank percentiles",
        "generator": {"python": platform.python_version(), "httpx": version("httpx"), "platform": platform.platform()},
        "timeout_seconds": args.timeout,
        "warmup_requests": 20,
        "phases": [],
        "cleanup": {},
    }
    maximum = max(level[0] for level in args.levels)
    limits = httpx.Limits(max_connections=maximum, max_keepalive_connections=maximum)
    async with httpx.AsyncClient(
        base_url=args.base_url.rstrip("/"), timeout=args.timeout, limits=limits,
        follow_redirects=False, trust_env=False,
    ) as client:
        try:
            healthy = await client.get("/health")
            healthy.raise_for_status()
            paths = ["/", "/health"]
            if args.allow_write:
                tank = await seed_test_data(client, report["cleanup"])
                paths = [
                    "/", "/health", "/api/aquariums",
                    f"/api/aquariums/{tank}/measurements",
                    f"/api/aquariums/{tank}/measurements_pivot",
                    f"/api/recommendations/{tank}",
                ]
            report["paths"] = paths
            for index in range(20):
                response = await client.get(paths[index % len(paths)])
                response.raise_for_status()
            for concurrency, requests in args.levels:
                result = await run_level(client, paths, concurrency, requests)
                report["phases"].append(result)
                print(
                    f"concurrency={concurrency} requests={requests} "
                    f"p95={result['p95_ms']}ms rps={result['requests_per_second']} errors={result['errors']}",
                    file=sys.stderr,
                )
        except (httpx.HTTPError, KeyError, ValueError, RuntimeError) as error:
            # Exception type is enough for diagnostics; avoid recording headers or credentials.
            report["setup_or_run_error"] = type(error).__name__
            print(f"Load check failed: {type(error).__name__}", file=sys.stderr)
        finally:
            tank = report["cleanup"].get("synthetic_aquarium_id")
            if tank is not None:
                try:
                    response = await protected_write(client, "DELETE", f"/api/aquariums/{tank}")
                    report["cleanup"]["aquarium_deleted"] = response.status_code == 200
                    report["cleanup"]["delete_status"] = response.status_code
                except (httpx.HTTPError, KeyError, ValueError):
                    report["cleanup"]["aquarium_deleted"] = False
    report["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
    report["total_measured_requests"] = sum(phase["requests"] for phase in report["phases"])
    report["total_errors"] = sum(phase["errors"] for phase in report["phases"])
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", required=True, help="Explicit test server URL, e.g. http://127.0.0.1:8000")
    parser.add_argument("--levels", type=parse_levels, default=parse_levels("1:100,10:300,30:600"))
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--output", type=Path, default=Path("artifacts/load.json"))
    parser.add_argument("--allow-write", action="store_true", help="Create synthetic data; use a disposable test database")
    args = parser.parse_args()
    target = urlsplit(args.base_url)
    if target.scheme not in {"http", "https"} or not target.hostname or target.username or target.password or target.query or target.fragment or target.path not in {"", "/"}:
        parser.error("--base-url must be an http(s) origin without credentials, path, query or fragment")
    if not 0 < args.timeout <= 120:
        parser.error("--timeout must be between 0 and 120 seconds")
    report = asyncio.run(run(args))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Results saved: {args.output}")
    return int(bool(
        report.get("setup_or_run_error") or report["total_errors"]
        or report["cleanup"].get("aquarium_deleted") is False
    ))


if __name__ == "__main__":
    raise SystemExit(main())
