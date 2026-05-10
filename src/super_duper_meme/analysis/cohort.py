from __future__ import annotations

import math
import statistics
from collections import defaultdict
from datetime import datetime, timezone

from super_duper_meme.analysis.schemas import (
    CohortConsensusEntry,
    CohortContrarianPair,
    CohortSummary,
)
from super_duper_meme.polymarket.leaderboard import Trader
from super_duper_meme.polymarket.markets import MarketInfo
from super_duper_meme.polymarket.portfolios import WalletPortfolio


SCORE_WEIGHTS = {
    "hold_rate": 0.40,
    "weighted_hold": 0.30,
    "recent_flow": 0.20,
    "recency": 0.10,
}


def rank_weight(rank: int) -> float:
    """Gentle decay: 1 / log2(rank + 2). Rank 1 -> ~0.63, rank 20 -> ~0.22."""
    return 1.0 / math.log2(rank + 2)


def _normalize_outcome(raw: str) -> str:
    val = (raw or "").strip().upper()
    if val in {"YES", "Y", "TRUE"}:
        return "YES"
    if val in {"NO", "N", "FALSE"}:
        return "NO"
    return val or "YES"


def _primary_sector(tags: list[str]) -> str:
    if not tags:
        return "uncategorized"
    return tags[0].lower()


def aggregate(
    *,
    traders: list[Trader],
    portfolios: list[WalletPortfolio],
    markets_by_token: dict[str, MarketInfo],
    midpoints: dict[str, float],
    period: str,
    metric: str,
    now: datetime | None = None,
) -> CohortSummary:
    """Build the deterministic CohortSummary the AI analyst will read.

    `markets_by_token` is keyed by CLOB token id. Positions reference their
    `asset` (token id), so we can resolve every position to a market.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    cohort_size = len(traders)
    if cohort_size == 0:
        return CohortSummary(
            as_of_utc=now.isoformat(),
            period=period,
            metric=metric,
            cohort_size=0,
            consensus=[],
        )

    portfolio_by_wallet = {p.wallet.lower(): p for p in portfolios}
    rank_by_wallet = {t.proxy_wallet.lower(): t.rank for t in traders}

    # Group positions across the cohort by (condition_id, outcome)
    holders_by_market: dict[tuple[str, str], list[tuple[Trader, float]]] = defaultdict(list)
    market_meta: dict[tuple[str, str], dict] = {}

    for trader in traders:
        portfolio = portfolio_by_wallet.get(trader.proxy_wallet.lower())
        if portfolio is None:
            continue
        for pos in portfolio.positions:
            if not pos.condition_id:
                continue
            outcome = _normalize_outcome(pos.outcome)
            key = (pos.condition_id, outcome)
            holders_by_market[key].append((trader, pos.current_value))
            if key not in market_meta:
                market = markets_by_token.get(pos.asset)
                slug = pos.slug or (market.slug if market else "")
                question = pos.title or (market.question if market else "")
                tags = market.tags if market else []
                price = midpoints.get(pos.asset, 0.0)
                market_meta[key] = {
                    "slug": slug,
                    "question": question,
                    "asset": pos.asset,
                    "tags": tags,
                    "current_price": price,
                }

    # Recent net flow (BUY +, SELL -) per (condition_id, outcome)
    flow_by_market: dict[tuple[str, str], float] = defaultdict(float)
    last_trade_by_market: dict[tuple[str, str], int] = {}
    for portfolio in portfolios:
        for trade in portfolio.trades:
            if not trade.condition_id:
                continue
            outcome = _normalize_outcome(trade.outcome or "")
            key = (trade.condition_id, outcome)
            sign = 1.0 if trade.side == "BUY" else -1.0 if trade.side == "SELL" else 0.0
            flow_by_market[key] += sign * trade.size
            prev = last_trade_by_market.get(key, 0)
            if trade.timestamp > prev:
                last_trade_by_market[key] = trade.timestamp

    # Build raw consensus rows
    raw_rows: list[dict] = []
    max_weighted_hold = 0.0
    max_abs_flow = 0.0

    for key, holders in holders_by_market.items():
        condition_id, outcome = key
        meta = market_meta[key]
        n_holders = len(holders)
        hold_rate = n_holders / cohort_size
        weighted_hold = sum(rank_weight(rank_by_wallet[t.proxy_wallet.lower()]) for t, _ in holders)
        max_weighted_hold = max(max_weighted_hold, weighted_hold)

        portfolio_shares: list[float] = []
        for t, value in holders:
            total = portfolio_by_wallet[t.proxy_wallet.lower()].total_value
            if total > 0:
                portfolio_shares.append(value / total)
        conviction_median = statistics.median(portfolio_shares) if portfolio_shares else 0.0

        flow = flow_by_market.get(key, 0.0)
        max_abs_flow = max(max_abs_flow, abs(flow))

        last_ts = last_trade_by_market.get(key)
        if last_ts:
            recency_days = max(0.0, (now.timestamp() - last_ts) / 86400.0)
        else:
            recency_days = 999.0

        raw_rows.append(
            {
                "key": key,
                "condition_id": condition_id,
                "outcome": outcome,
                "slug": meta["slug"],
                "question": meta["question"],
                "asset": meta["asset"],
                "sector": _primary_sector(meta["tags"]),
                "current_price": meta["current_price"],
                "holders": n_holders,
                "hold_rate": hold_rate,
                "weighted_hold": weighted_hold,
                "conviction_median": conviction_median,
                "recent_flow": flow,
                "recency_days": recency_days,
                "holder_wallets": [t.proxy_wallet for t, _ in holders],
            }
        )

    # Compose the score with normalized components
    consensus: list[CohortConsensusEntry] = []
    for row in raw_rows:
        wh_norm = (row["weighted_hold"] / max_weighted_hold) if max_weighted_hold > 0 else 0.0
        flow_norm = (
            (max(row["recent_flow"], 0.0) / max_abs_flow) if max_abs_flow > 0 else 0.0
        )
        # Recency decay: 1.0 for today, falling to ~0 over 30 days
        recency_decay = math.exp(-row["recency_days"] / 14.0)
        score = (
            SCORE_WEIGHTS["hold_rate"] * row["hold_rate"]
            + SCORE_WEIGHTS["weighted_hold"] * wh_norm
            + SCORE_WEIGHTS["recent_flow"] * flow_norm
            + SCORE_WEIGHTS["recency"] * recency_decay
        )
        score = max(0.0, min(1.0, score))
        consensus.append(
            CohortConsensusEntry(
                market_slug=row["slug"],
                market_question=row["question"],
                condition_id=row["condition_id"],
                asset=row["asset"],
                outcome=row["outcome"],
                sector=row["sector"],
                holders=row["holders"],
                cohort_size=cohort_size,
                hold_rate=round(row["hold_rate"], 4),
                weighted_hold=round(row["weighted_hold"], 4),
                weighted_score=round(score, 4),
                recent_flow=round(row["recent_flow"], 2),
                conviction_median=round(row["conviction_median"], 4),
                recency_days=round(row["recency_days"], 2),
                holder_wallets=row["holder_wallets"],
                current_price=round(row["current_price"], 4),
            )
        )

    consensus.sort(key=lambda c: c.weighted_score, reverse=True)

    # Contrarian pairs: same condition_id with both YES and NO holders
    contrarian: list[CohortContrarianPair] = []
    by_condition: dict[str, dict[str, CohortConsensusEntry]] = defaultdict(dict)
    for entry in consensus:
        by_condition[entry.condition_id][entry.outcome] = entry
    for sides in by_condition.values():
        if "YES" in sides and "NO" in sides:
            yes = sides["YES"]
            no = sides["NO"]
            contrarian.append(
                CohortContrarianPair(
                    market_slug=yes.market_slug or no.market_slug,
                    market_question=yes.market_question or no.market_question,
                    yes_holders=yes.holder_wallets,
                    no_holders=no.holder_wallets,
                )
            )

    # Sector concentration: share of total cohort current_value per sector
    sector_value: dict[str, float] = defaultdict(float)
    total_value = 0.0
    for portfolio in portfolios:
        for pos in portfolio.positions:
            market = markets_by_token.get(pos.asset)
            sector = _primary_sector(market.tags if market else [])
            sector_value[sector] += pos.current_value
            total_value += pos.current_value
    sector_concentration = (
        {k: round(v / total_value, 4) for k, v in sector_value.items()}
        if total_value > 0
        else {}
    )

    # Recent exits: titles that closed within the window
    recent_exits: list[str] = []
    seen_exit: set[str] = set()
    for portfolio in portfolios:
        for title in portfolio.closed_titles:
            if title not in seen_exit:
                seen_exit.add(title)
                recent_exits.append(title)

    # New inflows: markets where every holder's most recent trade is BUY in window
    inflow_titles: list[str] = []
    seen_inflow: set[str] = set()
    for entry in consensus:
        if entry.recent_flow > 0 and entry.recency_days <= 7 and entry.holders >= 2:
            label = entry.market_question or entry.market_slug
            if label and label not in seen_inflow:
                seen_inflow.add(label)
                inflow_titles.append(label)

    return CohortSummary(
        as_of_utc=now.isoformat(),
        period=period,
        metric=metric,
        cohort_size=cohort_size,
        consensus=consensus,
        contrarian_pairs=contrarian,
        sector_concentration=sector_concentration,
        new_inflows=inflow_titles[:20],
        recent_exits=recent_exits[:20],
    )
