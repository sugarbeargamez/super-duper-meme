from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from super_duper_meme.config import CACHE_TTL_SECONDS
from super_duper_meme.polymarket.client import DATA_API, PolymarketClient


@dataclass
class Position:
    condition_id: str
    asset: str  # CLOB token id
    outcome: str  # "Yes" / "No" or other
    size: float
    avg_price: float
    current_value: float
    cash_pnl: float
    percent_pnl: float
    title: str
    slug: str | None = None


@dataclass
class TradeEvent:
    timestamp: int  # unix seconds
    side: str  # "BUY" / "SELL"
    size: float
    price: float
    asset: str  # CLOB token id
    condition_id: str | None
    outcome: str | None
    title: str | None


@dataclass
class WalletPortfolio:
    wallet: str
    positions: list[Position] = field(default_factory=list)
    trades: list[TradeEvent] = field(default_factory=list)
    closed_titles: list[str] = field(default_factory=list)
    total_value: float = 0.0


async def fetch_portfolio(
    client: PolymarketClient,
    wallet: str,
    *,
    since: datetime | None,
    max_positions: int = 500,
    max_trades: int = 500,
) -> WalletPortfolio:
    positions_task = _fetch_positions(client, wallet, max_records=max_positions)
    trades_task = _fetch_recent_trades(
        client, wallet, since=since, max_records=max_trades
    )
    closed_task = _fetch_closed_titles(client, wallet)

    positions, trades, closed = await asyncio.gather(
        positions_task, trades_task, closed_task
    )
    total_value = sum(p.current_value for p in positions)
    return WalletPortfolio(
        wallet=wallet.lower(),
        positions=positions,
        trades=trades,
        closed_titles=closed,
        total_value=total_value,
    )


async def fetch_portfolios(
    client: PolymarketClient,
    wallets: list[str],
    *,
    period_days: int | None,
) -> list[WalletPortfolio]:
    since = (
        datetime.now(timezone.utc) - timedelta(days=period_days)
        if period_days
        else None
    )
    tasks = [fetch_portfolio(client, w, since=since) for w in wallets]
    return await asyncio.gather(*tasks)


async def _fetch_positions(
    client: PolymarketClient, wallet: str, *, max_records: int
) -> list[Position]:
    rows = await client.paginate(
        f"{DATA_API}/positions",
        params={
            "user": wallet,
            "sizeThreshold": 1,
            "sortBy": "CURRENT",
            "sortDirection": "DESC",
        },
        cache_ttl=CACHE_TTL_SECONDS["positions"],
        max_records=max_records,
    )
    out: list[Position] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        out.append(
            Position(
                condition_id=str(row.get("conditionId") or row.get("condition_id") or ""),
                asset=str(row.get("asset") or row.get("tokenId") or ""),
                outcome=str(row.get("outcome") or ""),
                size=float(row.get("size") or 0.0),
                avg_price=float(row.get("avgPrice") or row.get("avg_price") or 0.0),
                current_value=float(row.get("currentValue") or row.get("current_value") or 0.0),
                cash_pnl=float(row.get("cashPnl") or row.get("cash_pnl") or 0.0),
                percent_pnl=float(row.get("percentPnl") or row.get("percent_pnl") or 0.0),
                title=str(row.get("title") or row.get("question") or ""),
                slug=row.get("slug"),
            )
        )
    return out


async def _fetch_recent_trades(
    client: PolymarketClient,
    wallet: str,
    *,
    since: datetime | None,
    max_records: int,
) -> list[TradeEvent]:
    params: dict[str, object] = {
        "user": wallet,
        "type": "TRADE",
        "sortBy": "TIMESTAMP",
        "sortDirection": "DESC",
    }
    if since is not None:
        params["start"] = int(since.timestamp())

    rows = await client.paginate(
        f"{DATA_API}/activity",
        params=params,
        cache_ttl=CACHE_TTL_SECONDS["activity"],
        max_records=max_records,
    )
    out: list[TradeEvent] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        ts_raw = row.get("timestamp") or row.get("time") or 0
        try:
            ts = int(ts_raw)
        except (TypeError, ValueError):
            ts = 0
        out.append(
            TradeEvent(
                timestamp=ts,
                side=str(row.get("side") or "").upper(),
                size=float(row.get("size") or row.get("amount") or 0.0),
                price=float(row.get("price") or 0.0),
                asset=str(row.get("asset") or row.get("tokenId") or ""),
                condition_id=row.get("conditionId") or row.get("condition_id"),
                outcome=row.get("outcome"),
                title=row.get("title"),
            )
        )
    return out


async def _fetch_closed_titles(
    client: PolymarketClient, wallet: str
) -> list[str]:
    """Closed positions — surfaced as a list of titles for cohort 'recent exits'."""
    try:
        rows = await client.paginate(
            f"{DATA_API}/closedpositions",
            params={"user": wallet},
            cache_ttl=CACHE_TTL_SECONDS["closedpositions"],
            max_records=200,
        )
    except Exception:
        return []
    titles: list[str] = []
    for row in rows:
        if isinstance(row, dict):
            title = row.get("title") or row.get("question")
            if title:
                titles.append(str(title))
    return titles
