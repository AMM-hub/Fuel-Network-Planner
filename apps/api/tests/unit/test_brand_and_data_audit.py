"""Brand-neutrality, ODbL manifest, and synthetic-data DB invariant audit (Guard #2)."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from sqlalchemy import create_engine, text

BRAND_PATTERN = re.compile(
    r"\b(bapco|aramco|adnoc|enoc|emarat|woqod|exxon|exxonmobil|chevron|"
    r"totalenergies|caltex|texaco|petronas|sabic|royal dutch shell|"
    r"shell oil|shell station|bp plc)\b",
    re.IGNORECASE,
)
SKIP_DIRS = {
    ".venv",
    "node_modules",
    ".nuxt",
    ".output",
    "__pycache__",
    ".pytest_cache",
    ".git",
    "backups",
    "playwright-report",
    "test-results",
}
SKIP_EXTS = {".png", ".jpg", ".jpeg", ".ico", ".woff", ".woff2", ".pdf", ".dump"}


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _resolve_default_db_url() -> str:
    env_url = os.environ.get("DATABASE_URL")
    if env_url:
        return env_url
    env_file = _repo_root() / ".env"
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


def test_brand_neutrality_static_scan():
    root = _repo_root()
    self_path = Path(__file__).resolve()
    violations: list[str] = []

    for sub in ("apps", "data", "docs"):
        base = root / sub
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            if path.resolve() == self_path:
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if path.suffix.lower() in SKIP_EXTS:
                continue
            txt = path.read_text(encoding="utf-8", errors="ignore")
            matches = sorted(set(m.lower() for m in BRAND_PATTERN.findall(txt)))
            if matches:
                violations.append(f"{path.relative_to(root)}: {matches}")

    assert not violations, f"Brand-neutrality violations found: {violations}"


def test_osm_manifest_excludes_real_fuel_pois_and_credits_odbl():
    manifest_path = _repo_root() / "data" / "osm" / "processed" / "manifest.json"
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["fuel_station_pois_imported"] is False
    assert "OpenStreetMap" in manifest["attribution_text"]
    assert "ODbL" in manifest["license_label"]


def test_database_synthetic_and_estimate_invariants():
    engine = create_engine(_resolve_default_db_url())
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM fnp.stations WHERE is_synthetic IS NOT TRUE")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM fnp.station_hourly_grade WHERE synthetic IS NOT TRUE")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM fnp.fleet_vehicles WHERE synthetic IS NOT TRUE")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM fnp.model_runs WHERE is_estimate IS NOT TRUE")).scalar_one() == 0


LOCAL_PATH_PATTERN = re.compile(r"(?:[A-Za-z]:\\{1,2}Users\\|/Users/|/home/[a-zA-Z0-9._-]+/)")


def test_no_leaked_local_host_paths():
    root = _repo_root()
    self_path = Path(__file__).resolve()
    violations: list[str] = []
    for sub in ("apps", "data", "docs"):
        base = root / sub
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.resolve() == self_path:
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if path.suffix.lower() in SKIP_EXTS:
                continue
            txt = path.read_text(encoding="utf-8", errors="ignore")
            matches = LOCAL_PATH_PATTERN.findall(txt)
            if matches:
                violations.append(f"{path.relative_to(root)}: {sorted(set(matches))}")
    assert not violations, f"Leaked local host path(s) found: {violations}"
