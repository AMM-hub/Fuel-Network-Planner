"""Warm latency benchmark verifying POST /api/v1/simulations/what-if meets p95 < 1000 ms."""
from __future__ import annotations

import os
import statistics
import time
from pathlib import Path

from fastapi.testclient import TestClient

from fuelnet.config.settings import get_settings
from fuelnet.main import create_app
from fuelnet.repositories.db import reset_engine


def _resolve_default_db_url() -> str:
    env_url = os.environ.get("DATABASE_URL")
    if env_url:
        return env_url
    env_file = Path(__file__).resolve().parents[4] / ".env"
    values: dict[str, str] = {}
    if env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    pwd = values.get("POSTGRES_PASSWORD", "fuelnet_dev_only")
    port = values.get("POSTGRES_HOST_PORT", "5436")
    return f"postgresql+psycopg://fuelnet:{pwd}@localhost:{port}/fuelnet"


def test_what_if_warm_p95_under_1000ms():
    os.environ["DATABASE_URL"] = _resolve_default_db_url()
    get_settings.cache_clear()
    reset_engine()

    payload = {
        "scenario_id": "demo-42017",
        "candidate_site": {"longitude": 50.5380, "latitude": 26.2360, "snap_max_distance_m": 250.0},
        "design": {
            "gasoline_servers": 6,
            "diesel_servers": 2,
            "fuel_grades": ["91", "95", "DIESEL"],
            "tank_capacity_l_by_grade": {"91": 60000.0, "95": 45000.0, "DIESEL": 40000.0},
            "operating_hours": {"days": [0, 1, 2, 3, 4, 5, 6], "open": "05:00", "close": "01:00"},
        },
        "model_options": {
            "huff_alpha": 1.0,
            "travel_time_half_decay_minutes": 5.0,
            "urban_congestion_multiplier": 1.6,
            "outside_option_attractiveness": 0.65,
            "include_economics": True,
            "save_scenario": False,
        },
    }

    app = create_app()
    with TestClient(app) as client:
        # Warm-up call
        warm = client.post("/api/v1/simulations/what-if", json=payload)
        assert warm.status_code == 200
        assert warm.json()["status"] == "COMPLETED"

        timings_ms: list[float] = []
        for _ in range(20):
            t0 = time.perf_counter()
            resp = client.post("/api/v1/simulations/what-if", json=payload)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert resp.status_code == 200
            timings_ms.append(elapsed_ms)

    timings_sorted = sorted(timings_ms)
    mean_ms = statistics.mean(timings_sorted)
    p95_idx = min(len(timings_sorted) - 1, int(round(0.95 * (len(timings_sorted) - 1))))
    p95_ms = timings_sorted[p95_idx]
    print(f"\nWhat-If warm HTTP benchmark (n=20): mean={mean_ms:.2f} ms, p95={p95_ms:.2f} ms, max={timings_sorted[-1]:.2f} ms")
    assert p95_ms < 1000.0, f"Expected warm p95 < 1000 ms, got {p95_ms:.2f} ms"
