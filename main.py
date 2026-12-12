#!/usr/bin/env python3
"""CardPrice Watcher — an Archil-powered price-monitoring agent.

Usage:
    python main.py                 # real run against your Archil disk
    python main.py --dry-run       # no API key needed: local disk simulation
    python main.py --dry-run --seed-demo
                                   # seed a synthetic "yesterday" first, so
                                   # the first run already shows real diffs

Real runs talk to the Archil Control Plane REST API. Under Muse the
custom.archil connector helper supplies the credential; standalone,
set ARCHIL_API_KEY (and optionally ARCHIL_REGION, default
aws-us-east-1). ARCHIL_DISK_ID reuses an existing disk; otherwise a
disk named ARCHIL_DISK_NAME (default "cardprice-watcher") is found
or created.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cardprice_watcher import agent
from cardprice_watcher.storage import ArchilStore, LocalStore

# Synthetic baseline used only by --seed-demo. Prices are yesterday's
# plausible values so the demo diff has something to show; every seeded
# file is labelled as demo data.
DEMO_SEED = {
    "jingshan": {
        "chatgpt_plus": 112.0,
        "chatgpt_pro_5x": 630.0,
        "chatgpt_pro_20x": 1030.0,
        "chatgpt_pro_25x": 3150.0,
    },
    "priceai": {"chatgpt_plus": 105.0, "chatgpt_pro_20x": 990.0},
    "hmd": {"chatgpt_plus": 108.0, "chatgpt_pro_5x": 575.0},
}


def seed_demo(store) -> None:
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    sources = {}
    for source, skus in DEMO_SEED.items():
        sources[source] = {
            "source": source,
            "url": "",
            "skus": {
                sku: {"sku": sku, "name": f"demo seed ({sku})", "price": price}
                for sku, price in skus.items()
            },
        }
    snapshot = {
        "date": yesterday,
        "taken_at": f"{yesterday}T00:00:00+00:00",
        "demo_seed": True,
        "sources": sources,
    }
    store.put(f"snapshots/{yesterday}.json", json.dumps(snapshot, indent=2))
    print(f"seeded demo baseline for {yesterday}")


def main() -> int:
    parser = argparse.ArgumentParser(description="CardPrice Watcher")
    parser.add_argument("--dry-run", action="store_true",
                        help="simulate the Archil disk with a local directory")
    parser.add_argument("--seed-demo", action="store_true",
                        help="write a synthetic yesterday snapshot before running")
    parser.add_argument("--data-dir", default="data",
                        help="local disk directory for --dry-run (default: ./data)")
    args = parser.parse_args()

    if args.dry_run:
        store = LocalStore(Path(args.data_dir))
        print(f"dry-run mode: local disk at {Path(args.data_dir).resolve()}")
    else:
        try:
            store = ArchilStore()
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"connected to Archil disk {store.disk_id} ({store.disk_name})")

    if args.seed_demo:
        seed_demo(store)

    markdown = agent.run_once(store)
    print("\n----- daily report -----\n")
    print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
