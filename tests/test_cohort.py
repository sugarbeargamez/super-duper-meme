from __future__ import annotations

from datetime import datetime, timedelta, timezone

from super_duper_meme.analysis.cohort import aggregate, rank_weight
from super_duper_meme.polymarket.leaderboard import Trader
from super_duper_meme.polymarket.markets import MarketInfo
from super_duper_meme.polymarket.portfolios import (
    Position,
    TradeEvent,
    WalletPortfolio,
)


def _trader(rank: int, wallet: str) -> Trader:
    return Trader(
        rank=rank,
        proxy_wallet=wallet,
        user_name=f"u{rank}",
        volume=1000.0 * rank,
        pnl=500.0 * rank,
    )


def _position(condition_id: str, asset: str, outcome: str, value: float) -> Position:
    return Position(
        condition_id=condition_id,
        asset=asset,
        outcome=outcome,
        size=value * 2,
        avg_price=0.5,
        current_value=value,
        cash_pnl=10.0,
        percent_pnl=0.05,
        title=f"Will {condition_id} happen?",
        slug=condition_id,
    )


def _market(condition_id: str, token_yes: str, token_no: str, sector: str) -> MarketInfo:
    return MarketInfo(
        condition_id=condition_id,
        slug=condition_id,
        question=f"Will {condition_id} happen?",
        end_date="2026-12-31",
        tags=[sector],
        liquidity=1_000_000.0,
        clob_token_ids=[token_yes, token_no],
        outcomes=["Yes", "No"],
    )


def test_rank_weight_decays_monotonically():
    assert rank_weight(1) > rank_weight(2) > rank_weight(10) > rank_weight(50)
    # Rank 1: 1 / log2(3) ~ 0.6309
    assert abs(rank_weight(1) - 0.6309297535714574) < 1e-9


def test_aggregate_consensus_math():
    now = datetime(2026, 5, 10, tzinfo=timezone.utc)
    traders = [_trader(i, f"0xw{i}") for i in range(1, 4)]  # 3 traders, ranks 1..3

    # Market A YES: held by traders 1, 2, 3 (full consensus)
    # Market B YES: held by trader 1 only
    # Market B NO:  held by trader 2 only (contrarian split)
    portfolios = [
        WalletPortfolio(
            wallet="0xw1",
            positions=[
                _position("A", "tA_yes", "Yes", 100.0),
                _position("B", "tB_yes", "Yes", 50.0),
            ],
            trades=[
                TradeEvent(
                    timestamp=int((now - timedelta(days=1)).timestamp()),
                    side="BUY",
                    size=100.0,
                    price=0.5,
                    asset="tA_yes",
                    condition_id="A",
                    outcome="Yes",
                    title="A",
                ),
            ],
            total_value=150.0,
        ),
        WalletPortfolio(
            wallet="0xw2",
            positions=[
                _position("A", "tA_yes", "Yes", 200.0),
                _position("B", "tB_no", "No", 80.0),
            ],
            trades=[
                TradeEvent(
                    timestamp=int((now - timedelta(days=2)).timestamp()),
                    side="BUY",
                    size=200.0,
                    price=0.5,
                    asset="tA_yes",
                    condition_id="A",
                    outcome="Yes",
                    title="A",
                ),
            ],
            total_value=280.0,
        ),
        WalletPortfolio(
            wallet="0xw3",
            positions=[
                _position("A", "tA_yes", "Yes", 50.0),
            ],
            trades=[
                TradeEvent(
                    timestamp=int((now - timedelta(days=3)).timestamp()),
                    side="SELL",
                    size=10.0,
                    price=0.5,
                    asset="tA_yes",
                    condition_id="A",
                    outcome="Yes",
                    title="A",
                ),
            ],
            total_value=50.0,
        ),
    ]

    markets_by_token = {
        "tA_yes": _market("A", "tA_yes", "tA_no", "politics"),
        "tA_no": _market("A", "tA_yes", "tA_no", "politics"),
        "tB_yes": _market("B", "tB_yes", "tB_no", "sports"),
        "tB_no": _market("B", "tB_yes", "tB_no", "sports"),
    }
    midpoints = {"tA_yes": 0.62, "tA_no": 0.38, "tB_yes": 0.40, "tB_no": 0.60}

    summary = aggregate(
        traders=traders,
        portfolios=portfolios,
        markets_by_token=markets_by_token,
        midpoints=midpoints,
        period="week",
        metric="pnl",
        now=now,
    )

    assert summary.cohort_size == 3
    by_key = {(c.condition_id, c.outcome): c for c in summary.consensus}

    a_yes = by_key[("A", "YES")]
    assert a_yes.holders == 3
    assert a_yes.hold_rate == 1.0
    expected_weighted = rank_weight(1) + rank_weight(2) + rank_weight(3)
    assert abs(a_yes.weighted_hold - round(expected_weighted, 4)) < 1e-3
    # Net flow: +100 +200 -10 = +290
    assert a_yes.recent_flow == 290.0
    assert a_yes.current_price == 0.62
    assert a_yes.sector == "politics"

    b_yes = by_key[("B", "YES")]
    b_no = by_key[("B", "NO")]
    assert b_yes.holders == 1
    assert b_no.holders == 1
    assert abs(b_yes.hold_rate - 1 / 3) < 1e-3  # rounded to 4 decimals

    # Top entry is fully-consensus A YES
    assert summary.consensus[0].condition_id == "A"
    assert summary.consensus[0].outcome == "YES"

    # Contrarian pair: B has both YES and NO holders
    assert any(p.market_slug == "B" for p in summary.contrarian_pairs)

    # Sector concentration sums to 1.0 (within rounding)
    assert summary.sector_concentration
    assert abs(sum(summary.sector_concentration.values()) - 1.0) < 0.01


def test_aggregate_empty_cohort():
    summary = aggregate(
        traders=[],
        portfolios=[],
        markets_by_token={},
        midpoints={},
        period="week",
        metric="pnl",
        now=datetime(2026, 5, 10, tzinfo=timezone.utc),
    )
    assert summary.cohort_size == 0
    assert summary.consensus == []
    assert summary.contrarian_pairs == []
