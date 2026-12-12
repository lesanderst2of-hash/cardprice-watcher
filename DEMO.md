# Demo video outline (2–3 minutes)

Goal: show a real agent doing real work on Archil — persistent memory,
serverless tool calls, and checkpoint/branch time travel — in one take.

## 0:00–0:20 — The problem (talking head or voiceover over terminal)

"I run a small shop selling ChatGPT subscriptions. Prices across the
market move every day, and I need to know when competitors undercut me.
So I built an agent that watches prices for me — and its entire memory
lives on an Archil disk."

## 0:20–0:50 — Run the agent (screen: terminal)

```bash
export ARCHIL_API_KEY=key-...
python main.py
```

Narrate the five steps as they print:
1. Fetching live prices from my shop's public API and three comparison sites
2. Loading yesterday's snapshot **from the disk** — "the process is new, the memory isn't"
3. Writing today's snapshot back
4. Checkpoint + branch, then a serverless exec computing history stats
5. Diff + daily report

## 0:50–1:20 — Show the report (screen: reports/latest.md rendered)

Walk through: price changes table (what moved since yesterday), shop vs
market-low gap table ("Pro 5x: I'm ¥49 above the market low — that's
the actionable bit"), and the history-stats block.

Point out: "These stats were computed by a serverless tool call —
`disk.exec` booted a microVM with my disk mounted, ran Python over
every snapshot, and shut down. Nothing runs between my daily runs."

## 1:20–1:50 — Prove persistence (screen: Archil console + second run)

- Open the Archil console: show the `cardprice-watcher` disk with
  `snapshots/` and `reports/` accumulating.
- Run `python main.py` again: it finds today's snapshot already there
  and diffs against yesterday — memory survives process death because
  it was never in the process.

## 1:50–2:20 — Time travel (screen: terminal)

Show the branch created for today (`watch-YYYY-MM-DD`) in the console /
`disk.list_branches()`. Explain: "Every run checkpoints the disk and
forks a copy-on-write branch. If tomorrow's data looks wrong, I can
mount yesterday's branch and diff it — `archil diff` — without touching
the live history. Checkpointing takes ~13 ms no matter how big the
disk gets."

Optional beat: re-run with `--seed-demo` in dry-run mode to show the
diff lighting up with changes.

## 2:20–2:40 — Close

"CardPrice Watcher: a cron job and a Python script, but with a memory
that outlives every run — that's what Archil disks, serverless exec,
and branches give an agent. Repo link below."

## Recording checklist

- [ ] Terminal font ≥ 16pt, dark theme, window maximised
- [ ] `ARCHIL_API_KEY` exported but never visible on screen
- [ ] Pre-run once so a previous snapshot exists (diffs are non-empty)
- [ ] Have the Archil console open in a tab, logged in
- [ ] Report rendered in a Markdown preview for the 0:50 segment
- [ ] Total runtime ≤ 3:00; upload unlisted/public to YouTube
