from __future__ import annotations

import pytest

from super_duper_meme.ai.analyst import _parse_output
from super_duper_meme.polymarket.leaderboard import _parse_traders


def _sample_analyst_json() -> str:
    return """\
Here is the report:
```json
{
  "cohort_headline": "Top traders are loaded long on US politics this week.",
  "cohort_patterns": ["heavy politics tilt", "light on sports"],
  "trader_profiles": [
    {
      "wallet": "0xabc",
      "user_name": "alice",
      "rank": 1,
      "style_label": "politics-heavy",
      "notable_positions": ["fed-cut-march"],
      "one_line_thesis": "Bets on macro rate decisions."
    }
  ],
  "top_trades": [
    {
      "market_slug": "fed-cut-march",
      "market_question": "Will the Fed cut rates in March?",
      "outcome": "YES",
      "cohort_hold_pct": 0.6,
      "weighted_score": 0.72,
      "claude_confidence_pct": 0.55,
      "confidence_reasoning": "5 of 10 top traders hold this with strong recent inflows.",
      "current_price": 0.42,
      "recent_flow_24h": 12500.0,
      "sector": "politics"
    }
  ],
  "methodology_note": "Composite cohort score plus qualitative re-rank.",
  "caveats": ["Not financial advice", "small cohort"]
}
```
"""


def test_parse_output_handles_fenced_json():
    output = _parse_output(_sample_analyst_json())
    assert output.cohort_headline.startswith("Top traders")
    assert len(output.trader_profiles) == 1
    assert output.trader_profiles[0].style_label == "politics-heavy"
    assert len(output.top_trades) == 1
    trade = output.top_trades[0]
    assert trade.outcome == "YES"
    assert trade.cohort_hold_pct == 0.6


def test_parse_output_appends_disclaimer_if_missing():
    raw = """\
{
  "cohort_headline": "...",
  "cohort_patterns": [],
  "trader_profiles": [],
  "top_trades": [],
  "methodology_note": "x",
  "caveats": []
}
"""
    output = _parse_output(raw)
    assert any("Not financial advice" in c for c in output.caveats)


def test_parse_output_rejects_invalid_json():
    with pytest.raises(RuntimeError):
        _parse_output("this is not json at all")


def test_parse_traders_handles_alt_field_names():
    rows = [
        {"rank": 1, "proxyWallet": "0xAAA", "userName": "alice", "vol": 1000, "pnl": 500},
        {"rank": 2, "wallet": "0xBBB", "name": "bob", "volume": 2000, "profit": 1500},
        {"address": "0xCCC", "vol": 3000, "pnl": 100},  # no rank, falls back to index
    ]
    traders = _parse_traders(rows, metric="pnl")
    assert len(traders) == 3
    # Sorted by pnl desc: bob (1500), alice (500), 0xccc (100)
    assert traders[0].user_name == "bob"
    assert traders[0].rank == 1
    assert traders[1].user_name == "alice"
    assert traders[2].proxy_wallet == "0xccc"
