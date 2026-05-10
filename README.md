# super-duper-meme

An AI agent that analyzes the top traders on **Polymarket** and predicts the most
likely consensus trades, with explicit percentage confidence.

## What it does

1. Pulls the top *N* traders from Polymarket's leaderboard (P&L or volume,
   day/week/month/all-time).
2. Fetches each trader's open positions and recent trades.
3. Aggregates the cohort into deterministic signals — rank-weighted consensus,
   recent net flow, sector concentration, contrarian splits.
4. Sends those signals to Claude, which returns a ranked list of "top trades"
   with **percentage confidence** for each. The numeric cohort signals are
   computed in Python (transparent, reproducible); Claude *re-ranks* using
   judgment about price headroom, recency, and conviction.
5. Renders a Markdown + JSON report to `./reports/`.

> **Not financial advice.** Cohorts are small and biased toward recent winners.
> This is a research and educational tool. Do not trade on its output.

## Install

Requires Python 3.11+ and [`uv`](https://github.com/astral-sh/uv).

```bash
git clone https://github.com/sugarbeargamez/super-duper-meme.git
cd super-duper-meme
uv sync
```

## Run

```bash
export ANTHROPIC_API_KEY=sk-ant-...
uv run super-duper-meme --top 20 --period week --verbose
```

Outputs:

```
reports/report-2026-05-10T20-55-00Z.md
reports/report-2026-05-10T20-55-00Z.json
```

### Options

| Flag | Default | Description |
|------|---------|-------------|
| `--top` | 20 | Number of top traders to pull from the leaderboard. |
| `--period` | `week` | One of `day`, `week`, `month`, `all`. |
| `--metric` | `pnl` | Rank by `pnl` or `volume`. |
| `--top-trades` | 10 | How many predicted trades to surface in the report. |
| `--model` | `claude-sonnet-4-6` | Claude model id. |
| `--output-dir` | `./reports/` | Where to write reports. |
| `--cache-dir` | `~/.cache/super-duper-meme/` | On-disk JSON cache for API calls. |
| `--no-cache` | – | Skip the disk cache. |
| `--stdout` | – | Print Markdown to stdout instead of writing files. |
| `--json-only` | – | Skip the Markdown render. |
| `-v`, `--verbose` | – | Show step-by-step progress and Claude usage stats. |

## How the percentage confidence works

For each `(market, outcome)` across the cohort, the agent computes:

```
hold_rate     = holders / cohort_size                    # raw consensus
weighted_hold = Σ 1 / log2(rank + 2)  for holders        # rank-weighted
recent_flow   = Σ trade.size · sign(side)                # net BUY in window
recency_decay = exp(-days_since_last_cohort_trade / 14)

weighted_score = 0.40·hold_rate + 0.30·weighted_hold_norm
               + 0.20·recent_flow_norm + 0.10·recency_decay
```

The `weighted_score` is the deterministic baseline. Claude is then asked to
emit `claude_confidence_pct`, a re-ranked 0..1 confidence that incorporates
qualitative factors (current market price headroom, sector clustering,
single-whale risk, stale signal). Claude must echo the deterministic numbers
verbatim — it cannot invent or alter them.

## Caching and rate limits

API responses are cached on disk per endpoint with TTLs (leaderboard 5 min,
positions 2 min, markets 1 h, prices 30 s). The HTTP client self-throttles
to ~25 req/s and retries 429/5xx with exponential backoff. Reruns within
the cache TTL are nearly free and also benefit from Claude prompt caching
on the system + market-dictionary blocks.

## Develop

```bash
uv run pytest        # unit tests for cohort math + parsers
```

## Caveats

- The Polymarket leaderboard wire path is not formally documented; the client
  probes a small candidate set on first call.
- "Top trader" is a noisy signal — past P&L is not predictive on its own.
- Position values, prices, and flows are point-in-time snapshots; markets move.

Not financial advice.
