"""Fuel Network Planner CLI (`python -m fuelnet.cli <command>`)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from fuelnet.adapters.osm.bahrain_roads import fetch_and_save_bahrain_roads
from fuelnet.config.settings import get_settings
from fuelnet.domain.synthetic.generator import seed_demo_to_db
from fuelnet.repositories.db import get_session_factory


def cmd_fetch_osm(args: argparse.Namespace) -> None:
    settings = get_settings()
    output_dir = Path(args.output) if args.output else (settings.data_dir / "osm" / "processed")
    manifest = fetch_and_save_bahrain_roads(output_dir=output_dir, timeout_seconds=args.timeout)
    print(json.dumps(manifest, indent=2))


def cmd_seed_demo(args: argparse.Namespace) -> None:
    settings = get_settings()
    data_dir = Path(args.data_dir) if args.data_dir else settings.data_dir
    factory = get_session_factory()
    with factory() as session:
        manifest = seed_demo_to_db(
            session=session,
            data_dir=data_dir,
            seed=args.seed,
            start=args.start,
            days=args.days,
            stations_count=args.stations,
            reset=args.reset,
        )
    print(json.dumps(manifest, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fuelnet.cli", description="Fuel Network Planner CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_osm = sub.add_parser("fetch-osm", help="Fetch Bahrain drivable OSM roads into local GeoJSON")
    p_osm.add_argument("--output", default=None, help="Output directory (defaults to data/osm/processed)")
    p_osm.add_argument("--timeout", type=float, default=120.0)
    p_osm.set_defaults(func=cmd_fetch_osm)

    p_seed = sub.add_parser("seed-demo", help="Seed deterministic synthetic baseline into PostGIS")
    p_seed.add_argument("--seed", type=int, default=42017)
    p_seed.add_argument("--start", default="2026-01-05")
    p_seed.add_argument("--days", type=int, default=90)
    p_seed.add_argument("--stations", type=int, default=24)
    p_seed.add_argument("--scenario", default="all", choices=["all"])
    p_seed.add_argument("--data-dir", default=None)
    p_seed.add_argument("--reset", action="store_true")
    p_seed.set_defaults(func=cmd_seed_demo)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
