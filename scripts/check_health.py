#!/usr/bin/env python3
"""One-shot readiness and free-disk monitor. Prints JSON; exits 1 on a problem."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка приложения и свободного места")
    parser.add_argument("--url", default="http://127.0.0.1:8000/health")
    parser.add_argument("--timeout", type=float, default=5)
    parser.add_argument("--disk", type=Path, default=Path.cwd())
    parser.add_argument("--minimum-free-percent", type=float, default=15)
    args = parser.parse_args()
    if args.timeout <= 0 or not 0 <= args.minimum_free_percent <= 100:
        parser.error("timeout должен быть > 0, minimum-free-percent в диапазоне 0–100")
    result: dict = {"timestamp": datetime.now(timezone.utc).isoformat(), "status": "ok"}
    started = time.perf_counter()
    try:
        with urlopen(args.url, timeout=args.timeout) as response:
            payload = json.loads(response.read(65536))
            if (
                response.status != 200
                or not isinstance(payload, dict)
                or payload.get("status") != "ok"
                or payload.get("database") != "ok"
            ):
                raise ValueError("Неожиданный ответ health endpoint")
            result["application"] = "ok"
    except (HTTPError, URLError, OSError, ValueError) as exc:
        result["status"] = "critical"
        result["application"] = "failed"
        result["error"] = str(exc)
    result["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
    try:
        total, _, free = shutil.disk_usage(args.disk)
        free_percent = 100 * free / total
        result["disk_free_percent"] = round(free_percent, 2)
        if free_percent < args.minimum_free_percent:
            result["status"] = "critical"
            result["disk"] = "low_space"
        else:
            result["disk"] = "ok"
    except OSError as exc:
        result["status"] = "critical"
        result["disk"] = "failed"
        result["disk_error"] = str(exc)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
