from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field

from super_duper_meme.config import CACHE_TTL_SECONDS
from super_duper_meme.polymarket.client import (
    CLOB_API,
    GAMMA_API,
    PolymarketClient,
    PolymarketError,
)


@dataclass
class MarketInfo:
    condition_id: str
    slug: str
    question: str
    end_date: str | None
    tags: list[str] = field(default_factory=list)
    liquidity: float = 0.0
    clob_token_ids: list[str] = field(default_factory=list)
    outcomes: list[str] = field(default_factory=list)


async def fetch_markets_by_token_ids(
    client: PolymarketClient, token_ids: list[str]
) -> dict[str, MarketInfo]:
    """Map CLOB token id -> MarketInfo. Markets are deduped by condition_id."""
    unique = sorted({t for t in token_ids if t})
    if not unique:
        return {}
    chunks = [unique[i : i + 50] for i in range(0, len(unique), 50)]

    async def _fetch(chunk: list[str]) -> list[dict]:
        params = {"clob_token_ids": ",".join(chunk), "limit": 500}
        try:
            payload = await client.get_json(
                f"{GAMMA_API}/markets",
                params=params,
                cache_ttl=CACHE_TTL_SECONDS["markets"],
            )
        except PolymarketError:
            return []
        if isinstance(payload, list):
            return [r for r in payload if isinstance(r, dict)]
        if isinstance(payload, dict):
            inner = payload.get("data") or payload.get("results") or []
            return [r for r in inner if isinstance(r, dict)]
        return []

    chunk_results = await asyncio.gather(*[_fetch(c) for c in chunks])

    by_token: dict[str, MarketInfo] = {}
    for rows in chunk_results:
        for row in rows:
            info = _parse_market(row)
            if not info:
                continue
            for tok in info.clob_token_ids:
                by_token[tok] = info
    return by_token


def _parse_market(row: dict) -> MarketInfo | None:
    cond = row.get("conditionId") or row.get("condition_id")
    if not cond:
        return None
    raw_tokens = row.get("clobTokenIds") or row.get("clob_token_ids") or []
    if isinstance(raw_tokens, str):
        try:
            raw_tokens = json.loads(raw_tokens)
        except json.JSONDecodeError:
            raw_tokens = []
    raw_outcomes = row.get("outcomes") or []
    if isinstance(raw_outcomes, str):
        try:
            raw_outcomes = json.loads(raw_outcomes)
        except json.JSONDecodeError:
            raw_outcomes = []

    tags_raw = row.get("tags") or row.get("events") or []
    tags: list[str] = []
    if isinstance(tags_raw, list):
        for t in tags_raw:
            if isinstance(t, dict):
                label = t.get("label") or t.get("name") or t.get("slug")
                if label:
                    tags.append(str(label))
            elif isinstance(t, str):
                tags.append(t)

    return MarketInfo(
        condition_id=str(cond),
        slug=str(row.get("slug") or ""),
        question=str(row.get("question") or row.get("title") or ""),
        end_date=row.get("endDate") or row.get("end_date"),
        tags=tags,
        liquidity=float(row.get("liquidity") or row.get("liquidityNum") or 0.0),
        clob_token_ids=[str(t) for t in raw_tokens],
        outcomes=[str(o) for o in raw_outcomes],
    )


async def fetch_midpoints(
    client: PolymarketClient, token_ids: list[str]
) -> dict[str, float]:
    unique = sorted({t for t in token_ids if t})
    if not unique:
        return {}

    async def _one(token: str) -> tuple[str, float | None]:
        try:
            payload = await client.get_json(
                f"{CLOB_API}/midpoint",
                params={"token_id": token},
                cache_ttl=CACHE_TTL_SECONDS["midpoint"],
            )
        except PolymarketError:
            return token, None
        if isinstance(payload, dict):
            mid = payload.get("mid") or payload.get("midpoint") or payload.get("price")
            try:
                return token, float(mid) if mid is not None else None
            except (TypeError, ValueError):
                return token, None
        return token, None

    pairs = await asyncio.gather(*[_one(t) for t in unique])
    return {tok: mid for tok, mid in pairs if mid is not None}
