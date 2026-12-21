"""CLI and loader for the Twiggy Genie dataset report."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from backend.app.core.dataset_profile import DatasetProfile, format_report, profile_dataset

DEFAULT_DATA_DIR = Path("data") / "twiggy_genie_v1"


def _load_json(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Expected JSON list in {path}")
    return data


def _load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def load_dataset_profile(data_dir: Path = DEFAULT_DATA_DIR) -> DatasetProfile:
    restaurants = _load_json(data_dir / "restaurants.json")
    dishes = _load_json(data_dir / "dishes.json")
    intents = _load_json(data_dir / "intents.json")
    restaurants_csv = _load_csv(data_dir / "restaurants.csv")
    dishes_csv = _load_csv(data_dir / "dishes.csv")
    return profile_dataset(
        restaurants=restaurants,
        dishes=dishes,
        intents=intents,
        restaurants_csv=restaurants_csv,
        dishes_csv=dishes_csv,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print Twiggy Genie dataset profile report.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help="Path to extracted twiggy_genie_v1 dataset directory.",
    )
    args = parser.parse_args(argv)
    profile = load_dataset_profile(args.data_dir)
    print(format_report(profile))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
