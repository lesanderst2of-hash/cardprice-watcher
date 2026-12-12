"""Snapshot diffing and Markdown daily-report generation."""

from __future__ import annotations

SKU_LABELS = {
    "chatgpt_plus": "ChatGPT Plus",
    "chatgpt_pro_5x": "ChatGPT Pro 5x",
    "chatgpt_pro_20x": "ChatGPT Pro 20x",
    "chatgpt_pro_25x": "ChatGPT Pro 25x",
    "chatgpt_go": "ChatGPT Go",
}

# A move smaller than this (CNY) is treated as noise.
CHANGE_EPSILON = 0.5


def _price(snapshot: dict | None, source: str, sku: str) -> float | None:
    if not snapshot:
        return None
    entry = snapshot.get("sources", {}).get(source, {}).get("skus", {}).get(sku)
    return entry["price"] if entry else None


def diff_snapshots(today: dict, previous: dict | None) -> list[dict]:
    """Return one row per (source, sku) with today's price and the delta."""
    rows: list[dict] = []
    sources = today.get("sources", {})
    for source in sorted(sources):
        for sku in sorted(SKU_LABELS):
            price = _price(today, source, sku)
            if price is None:
                continue
            prev = _price(previous, source, sku)
            delta = None if prev is None else round(price - prev, 2)
            rows.append(
                {"source": source, "sku": sku, "price": price, "prev": prev, "delta": delta}
            )
    return rows


def market_gap(today: dict) -> list[dict]:
    """For each SKU: shop price vs the lowest comparison-site price."""
    gaps: list[dict] = []
    for sku in sorted(SKU_LABELS):
        shop = _price(today, "jingshan", sku)
        rivals = [
            (src, _price(today, src, sku))
            for src in ("priceai", "hmd", "aiapiprice")
            if _price(today, src, sku) is not None
        ]
        if shop is None or not rivals:
            continue
        best_src, best_price = min(rivals, key=lambda r: r[1])
        gaps.append(
            {
                "sku": sku,
                "shop": shop,
                "best_source": best_src,
                "best_price": best_price,
                "gap": round(shop - best_price, 2),
                "gap_pct": round((shop - best_price) / best_price * 100, 1),
            }
        )
    return gaps


def _fmt_delta(delta: float | None) -> str:
    if delta is None:
        return "new"
    if abs(delta) < CHANGE_EPSILON:
        return "—"
    arrow = "▲" if delta > 0 else "▼"
    return f"{arrow} {delta:+.2f}"


def render_report(today: dict, previous: dict | None, stats_text: str, branch_note: str) -> str:
    date = today["date"]
    rows = diff_snapshots(today, previous)
    gaps = market_gap(today)
    changes = [r for r in rows if r["delta"] is not None and abs(r["delta"]) >= CHANGE_EPSILON]

    lines: list[str] = []
    lines.append(f"# CardPrice Watcher — Daily Report {date}")
    lines.append("")
    lines.append(
        f"Snapshot taken at {today['taken_at']} (UTC). "
        + (
            f"Compared against {previous['date']}."
            if previous
            else "No previous snapshot — this run establishes the baseline."
        )
    )
    lines.append("")

    lines.append("## Price changes")
    lines.append("")
    if changes:
        lines.append("| Source | SKU | Today (¥) | Previous (¥) | Change |")
        lines.append("|---|---|---:|---:|---:|")
        for r in changes:
            lines.append(
                f"| {r['source']} | {SKU_LABELS[r['sku']]} | {r['price']:.2f} "
                f"| {r['prev']:.2f} | {_fmt_delta(r['delta'])} |"
            )
    else:
        lines.append("No price moved since the previous snapshot.")
    lines.append("")

    lines.append("## Shop vs market low")
    lines.append("")
    if gaps:
        lines.append("| SKU | jingshan.xin (¥) | Market low (¥) | Gap |")
        lines.append("|---|---:|---:|---:|")
        for g in gaps:
            lines.append(
                f"| {SKU_LABELS[g['sku']]} | {g['shop']:.2f} "
                f"| {g['best_price']:.2f} ({g['best_source']}) "
                f"| {g['gap']:+.2f} ({g['gap_pct']:+.1f}%) |"
            )
    else:
        lines.append("Not enough overlapping data to compute a market gap today.")
    lines.append("")

    lines.append("## All tracked prices")
    lines.append("")
    lines.append("| Source | SKU | Price (¥) | Change |")
    lines.append("|---|---|---:|---:|")
    for r in rows:
        lines.append(
            f"| {r['source']} | {SKU_LABELS[r['sku']]} | {r['price']:.2f} | {_fmt_delta(r['delta'])} |"
        )
    lines.append("")

    errors = [
        (name, src["error"])
        for name, src in today.get("sources", {}).items()
        if src.get("error")
    ]
    if errors:
        lines.append("## Source notes")
        lines.append("")
        for name, err in errors:
            lines.append(f"- `{name}`: {err}")
        lines.append("")

    lines.append("## History stats (serverless exec on the disk)")
    lines.append("")
    lines.append("```")
    lines.append(stats_text.strip())
    lines.append("```")
    lines.append("")
    lines.append(f"Disk snapshot: {branch_note}")
    lines.append("")
    lines.append("---")
    lines.append("*Generated by CardPrice Watcher on Archil — persistent disk, "
                 "serverless tool calls, checkpoint snapshots.*")
    return "\n".join(lines) + "\n"
