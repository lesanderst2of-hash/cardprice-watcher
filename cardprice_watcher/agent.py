"""CardPrice Watcher agent loop.

One run does the full cycle:

1. Fetch today's prices from the shop + comparison sites.
2. Load the previous snapshot from the disk (state that survives between
   runs because it lives on the Archil disk, not in the process).
3. Write today's snapshot to the disk (dated file + ``latest.json``).
4. Checkpoint the disk and fork a branch named after the run, so every
   day's state is preserved copy-on-write and can be re-entered later.
5. Run a serverless exec on the disk to compute history statistics
   (min/max/avg per SKU across all snapshots) — a tool call with no
   VM kept alive between runs.
6. Diff against yesterday, render the Markdown daily report, and write
   it back to the disk.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from . import fetchers, report as report_mod

# Executed on the disk (serverless exec in real mode, local subprocess in
# dry-run). Reads every snapshot under CPW_DISK_ROOT/snapshots and prints
# per-SKU history stats. Kept dependency-free (stdlib only) so it runs in
# a bare python image.
STATS_SCRIPT = r"""
import glob, json, os, statistics

root = os.environ["CPW_DISK_ROOT"]
files = sorted(glob.glob(os.path.join(root, "snapshots", "2*.json")))
series = {}
for path in files:
    with open(path, encoding="utf-8") as fh:
        snap = json.load(fh)
    for source, data in snap.get("sources", {}).items():
        for sku, entry in data.get("skus", {}).items():
            series.setdefault((source, sku), []).append(entry["price"])

print(f"snapshots on disk: {len(files)}")
for (source, sku), prices in sorted(series.items()):
    print(
        f"{source:9s} {sku:16s} n={len(prices)} "
        f"min=¥{min(prices):.2f} max=¥{max(prices):.2f} "
        f"avg=¥{statistics.mean(prices):.2f} last=¥{prices[-1]:.2f}"
    )
""".strip()


def build_snapshot(results: list[dict]) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "date": now.strftime("%Y-%m-%d"),
        "taken_at": now.isoformat(timespec="seconds"),
        "sources": {r["source"]: r for r in results},
    }


def load_previous(store, today_date: str) -> dict | None:
    """Latest snapshot strictly older than today, if any."""
    candidates = []
    for key in store.list_keys("snapshots"):
        name = key.rsplit("/", 1)[-1]
        if name.endswith(".json") and name[:10] < today_date:
            candidates.append(key)
    if not candidates:
        return None
    raw = store.get(sorted(candidates)[-1])
    return json.loads(raw) if raw else None


def run_once(store, log=print) -> str:
    log("[1/5] fetching prices (jingshan.xin, priceai.cc, hmd.ngo) ...")
    results = fetchers.fetch_all()
    for r in results:
        found = ", ".join(
            f"{sku}=¥{e['price']:.2f}" for sku, e in sorted(r["skus"].items())
        )
        log(f"      {r['source']}: {found or r.get('error', 'no data')}")

    today = build_snapshot(results)
    date = today["date"]

    log("[2/5] loading previous snapshot from disk ...")
    previous = load_previous(store, date)
    log(f"      previous: {previous['date'] if previous else 'none (baseline run)'}")

    log("[3/5] writing today's snapshot to disk ...")
    payload = json.dumps(today, ensure_ascii=False, indent=2)
    store.put(f"snapshots/{date}.json", payload)
    store.put("snapshots/latest.json", payload)

    log("[4/5] checkpoint, then serverless history stats ...")
    branch_note = store.checkpoint_and_branch(f"watch-{date}")
    log(f"      {branch_note}")
    stats_text = store.exec_stats(STATS_SCRIPT)
    for line in stats_text.strip().splitlines():
        log(f"      | {line}")

    log("[5/5] diffing and writing the daily report ...")
    markdown = report_mod.render_report(today, previous, stats_text, branch_note)
    store.put(f"reports/{date}.md", markdown)
    store.put("reports/latest.md", markdown)
    log(f"      report written: reports/{date}.md")
    return markdown
