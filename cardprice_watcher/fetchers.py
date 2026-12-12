"""Price fetchers.

Three public sources, one polite GET each per run:

- ``jingshan`` — the operator's own shop (https://jingshan.xin), a
  Dujiao-Next store. Read through its unauthenticated public REST API
  (``/api/v1/public/products``), with an HTML fallback.
- ``priceai`` — PriceAI (https://priceai.cc), a public price-comparison
  site. Lowest advertised price per SKU is extracted from the page.
- ``hmd`` — 货名单 (https://hmd.ngo), another public comparison site,
  handled the same way.

Everything is normalised onto canonical SKUs so sources can be compared
like-for-like. Extraction is best-effort and defensive: a source that
fails or yields nothing is reported as ``no data`` rather than crashing
the run.
"""

from __future__ import annotations

import re
import time

import requests

USER_AGENT = "CardPriceWatcher/0.1 (Archil Holiday Hackathon demo; 1 req/run)"
TIMEOUT = 20

# Canonical SKUs and the name patterns that identify them in the wild.
SKU_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("chatgpt_pro_25x", re.compile(r"pro[^0-9]{0,12}25\s*[x×]|25\s*[x×][^0-9]{0,12}pro|pro\s*500", re.I)),
    ("chatgpt_pro_20x", re.compile(r"pro[^0-9]{0,12}20\s*[x×]|20\s*[x×][^0-9]{0,12}pro|pro\s*200", re.I)),
    ("chatgpt_pro_5x", re.compile(r"pro[^0-9]{0,12}5\s*[x×]|5\s*[x×][^0-9]{0,12}pro|pro\s*100", re.I)),
    ("chatgpt_plus", re.compile(r"chatgpt\s*plus|gpt\s*plus|\bplus\b", re.I)),
    ("chatgpt_go", re.compile(r"chatgpt\s*go|\bgo\b", re.I)),
]

PRICE_RE = re.compile(r"[¥￥]\s*(\d{1,5}(?:\.\d{1,2})?)|(\d{1,5}(?:\.\d{1,2})?)\s*元")


def classify(name: str) -> str | None:
    for sku, pattern in SKU_PATTERNS:
        if pattern.search(name):
            return sku
    return None


def _get(url: str) -> requests.Response:
    """One GET, with a single polite retry on 429/5xx."""
    for attempt in range(2):
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
        if resp.status_code in (429, 500, 502, 503) and attempt == 0:
            time.sleep(5)
            continue
        resp.raise_for_status()
        return resp
    raise RuntimeError("unreachable")


def _walk_products(node, out: list[dict]) -> None:
    """Recursively collect {name, price} pairs from a Dujiao-Next payload."""
    if isinstance(node, dict):
        name = node.get("name") or node.get("title") or node.get("sku_name")
        price = None
        for key in ("price_amount", "price", "sale_price", "amount"):
            if node.get(key) is not None:
                price = node[key]
                break
        if name and price is not None:
            try:
                out.append({"name": str(name), "price": float(price)})
            except (TypeError, ValueError):
                pass
        for value in node.values():
            _walk_products(value, out)
    elif isinstance(node, list):
        for item in node:
            _walk_products(item, out)


def _lowest_by_sku(items: list[dict]) -> dict[str, dict]:
    best: dict[str, dict] = {}
    for item in items:
        sku = classify(item["name"])
        if not sku:
            continue
        if sku not in best or item["price"] < best[sku]["price"]:
            best[sku] = {"sku": sku, "name": item["name"], "price": item["price"]}
    return best


def fetch_jingshan() -> dict:
    """Read the shop's own prices via the Dujiao-Next public API."""
    base = "https://jingshan.xin"
    items: list[dict] = []
    for path in ("/api/v1/public/products", "/api/v1/products"):
        try:
            resp = _get(base + path)
            _walk_products(resp.json(), items)
            if items:
                break
        except Exception:
            continue
    if not items:
        # HTML fallback: scrape product names + prices off the storefront.
        html = _get(base + "/").text
        items = _extract_from_html(html)
    return {"source": "jingshan", "url": base, "skus": _lowest_by_sku(items)}


def _extract_from_html(html: str) -> list[dict]:
    """Best-effort (name, price) extraction from a comparison page.

    Strategy: flatten the page to text, then for every price found, look
    backwards in a small window for a product label. This copes with both
    server-rendered HTML and JSON blobs embedded in the page.
    """
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    items: list[dict] = []
    for match in PRICE_RE.finditer(text):
        price = float(match.group(1) or match.group(2))
        if price < 5 or price > 10000:  # ignore noise (fees, counts, ...)
            continue
        window = text[max(0, match.start() - 80) : match.start()]
        sku = classify(window)
        if sku:
            items.append({"name": window.strip()[-40:], "price": price})
    return items


def fetch_comparison(name: str, url: str) -> dict:
    html = _get(url).text
    items = _extract_from_html(html)
    return {"source": name, "url": url, "skus": _lowest_by_sku(items)}


def fetch_all() -> list[dict]:
    """Fetch every source once, politely spaced. Failures are recorded."""
    jobs = [
        ("jingshan", fetch_jingshan),
        ("priceai", lambda: fetch_comparison("priceai", "https://priceai.cc")),
        ("hmd", lambda: fetch_comparison("hmd", "https://hmd.ngo")),
        ("aiapiprice", lambda: fetch_comparison("aiapiprice", "https://aiapiprice.com")),
    ]
    results: list[dict] = []
    for name, fn in jobs:
        try:
            results.append(fn())
        except Exception as exc:  # noqa: BLE001 - one bad source != dead run
            results.append({"source": name, "url": "", "skus": {}, "error": str(exc)})
        time.sleep(1)  # be a good citizen: one request at a time
    return results
