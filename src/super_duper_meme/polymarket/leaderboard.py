from __future__ import annotations

from dataclasses import dataclass

from super_duper_meme.config import CACHE_TTL_SECONDS, Metric, Period, PERIOD_TO_WINDOW
from super_duper_meme.polymarket.client import (
    DATA_API,
    PolymarketClient,
    PolymarketError,
)


@dataclass
class Trader:
    rank: int
    proxy_wallet: str
    user_name: str | None
    volume: float
    pnl: float
    x_username: str | None = None


_LEADERBOARD_CANDIDATE_PATHS = [
    "/leaderboard",
    "/v1/leaderboard",
]
_WINDOW_PARAM_KEYS = ["window", "period"]


async def fetch_top_traders(
    client: PolymarketClient,
    *,
    period: Period,
    metric: Metric,
    n: int,
) -> list[Trader]:
    """Fetch the top N traders by P&L or volume for the given window.

    The exact wire path/param name for the leaderboard isn't formally documented,
    so we probe a small candidate set on first call. Whichever returns 200 with
    a list-shaped body wins.
    """
    window = PERIOD_TO_WINDOW[period]
    last_error: Exception | None = None

    for path in _LEADERBOARD_CANDIDATE_PATHS:
        for window_key in _WINDOW_PARAM_KEYS:
            params = {
                window_key: window,
                "metric": metric,
                "limit": max(n, 1),
            }
            try:
                payload = await client.get_json(
                    f"{DATA_API}{path}",
                    params=params,
                    cache_ttl=CACHE_TTL_SECONDS["leaderboard"],
                )
            except PolymarketError as exc:
                last_error = exc
                continue

            rows = _extract_rows(payload)
            if rows is None:
                continue

            traders = _parse_traders(rows, metric=metric)
            if traders:
                return traders[:n]

    raise PolymarketError(
        "Could not fetch leaderboard from any known Polymarket endpoint. "
        f"Last error: {last_error}"
    )


def _extract_rows(payload: object) -> list[dict] | None:
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in ("data", "results", "leaderboard", "items"):
            inner = payload.get(key)
            if isinstance(inner, list):
                return [r for r in inner if isinstance(r, dict)]
    return None


def _parse_traders(rows: list[dict], *, metric: Metric) -> list[Trader]:
    out: list[Trader] = []
    for idx, row in enumerate(rows):
        wallet = (
            row.get("proxyWallet")
            or row.get("proxy_wallet")
            or row.get("wallet")
            or row.get("address")
        )
        if not wallet:
            continue
        rank = int(row.get("rank") or (idx + 1))
        out.append(
            Trader(
                rank=rank,
                proxy_wallet=str(wallet).lower(),
                user_name=row.get("userName") or row.get("user_name") or row.get("name"),
                volume=float(row.get("vol") or row.get("volume") or 0.0),
                pnl=float(row.get("pnl") or row.get("profit") or 0.0),
                x_username=row.get("xUsername") or row.get("x_username"),
            )
        )
    if metric == "pnl":
        out.sort(key=lambda t: t.pnl, reverse=True)
    else:
        out.sort(key=lambda t: t.volume, reverse=True)
    for new_rank, t in enumerate(out, start=1):
        t.rank = new_rank
    return out
