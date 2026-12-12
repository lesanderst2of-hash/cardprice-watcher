# CardPrice Watcher

An agent that watches AI-subscription card prices across the market and
writes itself a daily report — with all of its memory living on an
[Archil](https://archil.com) disk.

Built for the **Archil Holiday Hackathon** (Dec 3–14, 2026).

## What it does

Every run, the agent:

1. **Fetches** current ChatGPT Plus/Pro prices from four public sources:
   - [jingshan.xin](https://jingshan.xin) — a Dujiao-Next card shop, read
     through its unauthenticated public REST API (`/api/v1/public/products`)
   - [PriceAI](https://priceai.cc), [货名单 hmd.ngo](https://hmd.ngo) and
     [别买贵 aiapiprice.com](https://aiapiprice.com) — public price-comparison
     sites; the lowest advertised price per SKU is extracted
2. **Remembers** — loads yesterday's snapshot from its Archil disk and
   writes today's next to it (`snapshots/YYYY-MM-DD.json`)
3. **Diffs** — detects price moves per SKU and computes how far the shop
   sits above the market low
4. **Reports** — renders a Markdown daily report (`reports/YYYY-MM-DD.md`)
   and writes it back to the disk

Prices are normalised onto canonical SKUs (`chatgpt_plus`,
`chatgpt_pro_5x`, `chatgpt_pro_20x`, `chatgpt_pro_25x`, `chatgpt_go`) so
sources can be compared like-for-like. A source that is down or
rate-limiting is recorded in the report instead of killing the run.
Fetching is deliberately polite: one request per source per run,
spaced out, with a single retry on 429/5xx.

## How it uses Archil

This is a *stateful* agent with no server of its own. Archil provides
every piece of its memory and compute:

- **Persistent disk as agent memory.** Snapshots and reports live on an
  Archil disk, managed through the Control Plane REST API
  (`GET/POST /api/disks` find-or-creates the `cardprice-watcher` disk).
  The agent process can die between runs; the disk — and therefore the
  price history — does not.
- **Serverless tool calls for everything.** Every file operation and
  the history statistics (min/max/avg per SKU across every snapshot)
  run as serverless exec calls (`POST /api/disks/{id}/exec`): a
  Firecracker microVM boots with the disk mounted at `/mnt/archil`,
  runs a small Python snippet in a `python:3.12-slim` image, returns
  stdout, and shuts down. Writes commit to the disk before the call
  returns, and no VM is kept alive while the agent "thinks". A full
  run costs about 7 tool calls — roughly $0.0004 at list price.
- **Checkpoints.** After writing each day's snapshot, the agent takes
  a named checkpoint of the disk (`archil checkpoints create` inside a
  serverless exec, where the disk is mounted). Each day's state is
  preserved immutably and can be branched or diffed later
  (`archil branches create`, `archil diff`) without disturbing the
  live history — git-style time travel for the agent's memory, at
  ~13 ms per checkpoint regardless of disk size. (Branch creation is
  a CLI/SDK operation; the public control-plane REST reference does
  not expose it, so the agent checkpoints and leaves branching to the
  operator.)

## How to run

Requires Python 3.10+.

```bash
pip install -r requirements.txt

# Try it with no Archil account — simulates the disk with a local folder
python main.py --dry-run --seed-demo

# Real run against your Archil disk
export ARCHIL_API_KEY=key-...
export ARCHIL_REGION=aws-us-east-1   # optional, this is the default
python main.py
```

`--seed-demo` writes a synthetic "yesterday" snapshot first, so even the
first run produces a real diff. In real mode the agent find-or-creates a
disk named `cardprice-watcher` (override with `ARCHIL_DISK_NAME`, or pin
one with `ARCHIL_DISK_ID`). See `.env.example`.

Run it daily from cron, CI, or any scheduler — each run is stateless
except for the disk:

```bash
# crontab: every day at 09:00
0 9 * * * cd /path/to/cardprice-watcher && python main.py >> watcher.log 2>&1
```

## Project layout

```
main.py                        CLI (--dry-run, --seed-demo)
cardprice_watcher/
  fetchers.py                  public price sources + SKU normalisation
  storage.py                   ArchilStore (real) / LocalStore (dry-run)
  agent.py                     the run loop: fetch → snapshot → branch → exec → report
  report.py                    snapshot diffing + Markdown report
```

## Sample output

```
[1/5] fetching prices (jingshan.xin, priceai.cc, hmd.ngo) ...
      jingshan: chatgpt_go=¥28.98, chatgpt_plus=¥110.00, chatgpt_pro_20x=¥1020.00, ...
      hmd: chatgpt_go=¥26.00, chatgpt_plus=¥55.00, chatgpt_pro_25x=¥2488.00
      aiapiprice: chatgpt_plus=¥18.75, chatgpt_pro_5x=¥581.00
[2/5] loading previous snapshot from disk ...
[3/5] writing today's snapshot to disk ...
[4/5] checkpoint + branch, then serverless history stats ...
[5/5] diffing and writing the daily report ...
```

The generated report lists price changes since yesterday, the shop's
gap to the market low per SKU, every tracked price, and history
statistics computed on the disk.
