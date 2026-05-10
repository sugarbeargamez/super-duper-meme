from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from super_duper_meme.analysis.cohort import aggregate
from super_duper_meme.polymarket.client import (
    CLOB_API,
    DATA_API,
    GAMMA_API,
    PolymarketClient,
)
from super_duper_meme.polymarket.leaderboard import fetch_top_traders
from super_duper_meme.polymarket.markets import (
    fetch_markets_by_token_ids,
    fetch_midpoints,
)
from super_duper_meme.polymarket.portfolios import fetch_portfolios


# Three traders, two markets, deterministic shapes that mirror what the
# documented Polymarket Data + Gamma + CLOB APIs return.
TRADERS = [
    {"rank": 1, "proxyWallet": "0xAAA", "userName": "alice", "vol": 100_000, "pnl": 50_000},
    {"rank": 2, "proxyWallet": "0xBBB", "userName": "bob", "vol": 80_000, "pnl": 40_000},
    {"rank": 3, "proxyWallet": "0xCCC", "userName": "carol", "vol": 60_000, "pnl": 30_000},
]

POSITIONS = {
    "0xaaa": [
        {
            "conditionId": "cond-A", "asset": "tA_yes", "outcome": "Yes",
            "size": 200, "avgPrice": 0.4, "currentValue": 100,
            "cashPnl": 20, "percentPnl": 0.25, "title": "Will A happen?", "slug": "market-a",
        },
        {
            "conditionId": "cond-B", "asset": "tB_yes", "outcome": "Yes",
            "size": 100, "avgPrice": 0.5, "currentValue": 50,
            "cashPnl": 0, "percentPnl": 0.0, "title": "Will B happen?", "slug": "market-b",
        },
    ],
    "0xbbb": [
        {
            "conditionId": "cond-A", "asset": "tA_yes", "outcome": "Yes",
            "size": 400, "avgPrice": 0.4, "currentValue": 200,
            "cashPnl": 40, "percentPnl": 0.25, "title": "Will A happen?", "slug": "market-a",
        },
        {
            "conditionId": "cond-B", "asset": "tB_no", "outcome": "No",
            "size": 200, "avgPrice": 0.5, "currentValue": 100,
            "cashPnl": 10, "percentPnl": 0.1, "title": "Will B happen?", "slug": "market-b",
        },
    ],
    "0xccc": [
        {
            "conditionId": "cond-A", "asset": "tA_yes", "outcome": "Yes",
            "size": 100, "avgPrice": 0.4, "currentValue": 50,
            "cashPnl": 10, "percentPnl": 0.25, "title": "Will A happen?", "slug": "market-a",
        },
    ],
}

NOW = datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc)
ACTIVITY = {
    "0xaaa": [
        {"timestamp": int(NOW.timestamp()) - 3600, "side": "BUY",
         "size": 200, "price": 0.4, "asset": "tA_yes", "conditionId": "cond-A",
         "outcome": "Yes", "title": "Will A happen?"},
    ],
    "0xbbb": [
        {"timestamp": int(NOW.timestamp()) - 7200, "side": "BUY",
         "size": 400, "price": 0.4, "asset": "tA_yes", "conditionId": "cond-A",
         "outcome": "Yes", "title": "Will A happen?"},
    ],
    "0xccc": [
        {"timestamp": int(NOW.timestamp()) - 90000, "side": "SELL",
         "size": 50, "price": 0.5, "asset": "tA_yes", "conditionId": "cond-A",
         "outcome": "Yes", "title": "Will A happen?"},
    ],
}

MARKETS = {
    "cond-A": {
        "conditionId": "cond-A", "slug": "market-a",
        "question": "Will A happen?", "endDate": "2026-12-31",
        "tags": [{"label": "Politics"}], "liquidity": 250_000,
        "clobTokenIds": json.dumps(["tA_yes", "tA_no"]),
        "outcomes": json.dumps(["Yes", "No"]),
    },
    "cond-B": {
        "conditionId": "cond-B", "slug": "market-b",
        "question": "Will B happen?", "endDate": "2026-12-31",
        "tags": [{"label": "Sports"}], "liquidity": 90_000,
        "clobTokenIds": json.dumps(["tB_yes", "tB_no"]),
        "outcomes": json.dumps(["Yes", "No"]),
    },
}

MIDPOINTS = {"tA_yes": 0.55, "tA_no": 0.45, "tB_yes": 0.30, "tB_no": 0.70}


def _handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url.startswith(f"{DATA_API}/leaderboard"):
        return httpx.Response(200, json=TRADERS)
    if url.startswith(f"{DATA_API}/positions"):
        wallet = request.url.params.get("user", "").lower()
        return httpx.Response(200, json=POSITIONS.get(wallet, []))
    if url.startswith(f"{DATA_API}/activity"):
        wallet = request.url.params.get("user", "").lower()
        return httpx.Response(200, json=ACTIVITY.get(wallet, []))
    if url.startswith(f"{DATA_API}/closedpositions"):
        return httpx.Response(200, json=[])
    if url.startswith(f"{GAMMA_API}/markets"):
        ids = request.url.params.get("clob_token_ids", "").split(",")
        out = []
        seen = set()
        for tid in ids:
            for cond_id, m in MARKETS.items():
                if tid in json.loads(m["clobTokenIds"]) and cond_id not in seen:
                    seen.add(cond_id)
                    out.append(m)
        return httpx.Response(200, json=out)
    if url.startswith(f"{CLOB_API}/midpoint"):
        tid = request.url.params.get("token_id", "")
        if tid in MIDPOINTS:
            return httpx.Response(200, json={"mid": MIDPOINTS[tid]})
        return httpx.Response(404, json={})
    return httpx.Response(404, json={"error": f"unmocked {url}"})


async def _run_pipeline(tmp_path):
    transport = httpx.MockTransport(_handler)
    client = PolymarketClient(cache_dir=tmp_path / "cache", no_cache=True)
    # Replace the underlying httpx client with a mocked one
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        transport=transport,
        headers={"User-Agent": "test", "Accept": "application/json"},
    )
    try:
        traders = await fetch_top_traders(client, period="week", metric="pnl", n=10)
        portfolios = await fetch_portfolios(
            client, [t.proxy_wallet for t in traders], period_days=7
        )
        token_ids = sorted({pos.asset for p in portfolios for pos in p.positions})
        markets_by_token = await fetch_markets_by_token_ids(client, token_ids)
        midpoints = await fetch_midpoints(client, token_ids)
        cohort = aggregate(
            traders=traders,
            portfolios=portfolios,
            markets_by_token=markets_by_token,
            midpoints=midpoints,
            period="week",
            metric="pnl",
            now=NOW,
        )
        return traders, portfolios, markets_by_token, midpoints, cohort
    finally:
        await client.close()


def test_pipeline_end_to_end_with_mocked_apis(tmp_path):
    traders, portfolios, markets_by_token, midpoints, cohort = asyncio.run(
        _run_pipeline(tmp_path)
    )

    # Leaderboard parsed correctly
    assert [t.user_name for t in traders] == ["alice", "bob", "carol"]
    assert [t.rank for t in traders] == [1, 2, 3]

    # Portfolios fetched per wallet
    by_wallet = {p.wallet: p for p in portfolios}
    assert len(by_wallet["0xaaa"].positions) == 2
    assert len(by_wallet["0xbbb"].positions) == 2
    assert len(by_wallet["0xccc"].positions) == 1

    # Recent trades captured
    assert len(by_wallet["0xaaa"].trades) == 1
    assert by_wallet["0xaaa"].trades[0].side == "BUY"

    # Markets resolved via CLOB token id
    assert markets_by_token["tA_yes"].slug == "market-a"
    assert markets_by_token["tA_yes"].tags == ["Politics"]
    assert markets_by_token["tB_yes"].slug == "market-b"

    # Midpoints fetched per token
    assert midpoints["tA_yes"] == 0.55
    assert midpoints["tB_no"] == 0.70

    # Cohort consensus: market-a YES is held by all 3 (full consensus)
    by_key = {(c.market_slug, c.outcome): c for c in cohort.consensus}
    a_yes = by_key[("market-a", "YES")]
    assert a_yes.holders == 3
    assert a_yes.hold_rate == 1.0
    assert a_yes.current_price == 0.55
    assert a_yes.sector == "politics"
    # Net flow = +200 +400 -50 = 550
    assert a_yes.recent_flow == 550.0

    # market-b shows the contrarian split (alice YES, bob NO)
    b_yes = by_key[("market-b", "YES")]
    b_no = by_key[("market-b", "NO")]
    assert b_yes.holders == 1
    assert b_no.holders == 1
    assert any(p.market_slug == "market-b" for p in cohort.contrarian_pairs)

    # Top consensus row should be A YES (full cohort, recent inflow, fresh)
    assert cohort.consensus[0].market_slug == "market-a"
    assert cohort.consensus[0].outcome == "YES"
    assert cohort.consensus[0].weighted_score > 0.5

    # Sector concentration adds up to 1.0
    assert abs(sum(cohort.sector_concentration.values()) - 1.0) < 0.01
    assert "politics" in cohort.sector_concentration
    assert "sports" in cohort.sector_concentration


def test_leaderboard_probe_falls_back_on_403(tmp_path):
    """If the first leaderboard path returns 4xx, the client tries the next candidate."""
    state = {"calls": []}

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"].append(str(request.url))
        # First two attempts (path /leaderboard with both window keys) -> 403
        if "/v1/leaderboard" in str(request.url):
            return httpx.Response(200, json=TRADERS)
        return httpx.Response(403, text="Forbidden")

    async def _run():
        transport = httpx.MockTransport(handler)
        client = PolymarketClient(cache_dir=tmp_path / "cache", no_cache=True)
        await client._client.aclose()
        client._client = httpx.AsyncClient(
            transport=transport,
            headers={"User-Agent": "test", "Accept": "application/json"},
        )
        try:
            return await fetch_top_traders(
                client, period="week", metric="pnl", n=3
            )
        finally:
            await client.close()

    traders = asyncio.run(_run())
    assert len(traders) == 3
    # We should have probed at least the failing path before succeeding
    assert any("/leaderboard" in url and "/v1/" not in url for url in state["calls"])
    assert any("/v1/leaderboard" in url for url in state["calls"])
