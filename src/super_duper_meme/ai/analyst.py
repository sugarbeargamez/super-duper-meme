from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any

from anthropic import Anthropic
from pydantic import ValidationError

from super_duper_meme.ai.prompts import METHODOLOGY_NOTE_FALLBACK, SYSTEM_PROMPT
from super_duper_meme.analysis.schemas import (
    AnalystOutput,
    CohortSummary,
    TraderRow,
)
from super_duper_meme.polymarket.markets import MarketInfo


@dataclass
class AnalystUsage:
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int


@dataclass
class AnalystResult:
    output: AnalystOutput
    usage: AnalystUsage
    raw_text: str


def _market_dict_payload(
    consensus_entries: list,
    markets_by_token: dict[str, MarketInfo],
    midpoints: dict[str, float],
) -> dict[str, Any]:
    """Build a deterministic slug -> market metadata dict.

    Includes only markets actually referenced in the cohort. Sort keys for
    cache stability.
    """
    by_condition: dict[str, MarketInfo] = {}
    for market in markets_by_token.values():
        by_condition[market.condition_id] = market

    slug_dict: dict[str, dict] = {}
    for entry in consensus_entries:
        market = by_condition.get(entry.condition_id)
        if not market:
            continue
        slug = entry.market_slug or market.slug
        if not slug or slug in slug_dict:
            continue
        yes_price = 0.0
        no_price = 0.0
        if len(market.clob_token_ids) >= 1:
            yes_price = midpoints.get(market.clob_token_ids[0], 0.0)
        if len(market.clob_token_ids) >= 2:
            no_price = midpoints.get(market.clob_token_ids[1], 0.0)
        slug_dict[slug] = {
            "question": market.question,
            "end_date": market.end_date,
            "tags": sorted(market.tags),
            "current_price_yes": round(yes_price, 4),
            "current_price_no": round(no_price, 4),
            "liquidity": round(market.liquidity, 2),
        }
    return dict(sorted(slug_dict.items()))


def build_user_payload(
    *,
    cohort: CohortSummary,
    traders: list[TraderRow],
    market_dict: dict[str, Any],
    top_trades_target: int,
) -> dict[str, Any]:
    return {
        "as_of_utc": cohort.as_of_utc,
        "window": cohort.period,
        "leaderboard_metric": cohort.metric,
        "cohort_size": cohort.cohort_size,
        "top_trades_target": top_trades_target,
        "traders": [t.model_dump() for t in traders],
        "cohort_signals": {
            "consensus": [c.model_dump() for c in cohort.consensus[:50]],
            "contrarian_pairs": [c.model_dump() for c in cohort.contrarian_pairs[:20]],
            "sector_concentration": cohort.sector_concentration,
            "new_inflows": cohort.new_inflows,
            "recent_exits": cohort.recent_exits,
        },
        "market_dict": market_dict,
    }


def run_analyst(
    *,
    cohort: CohortSummary,
    traders: list[TraderRow],
    markets_by_token: dict[str, MarketInfo],
    midpoints: dict[str, float],
    top_trades_target: int,
    model: str,
    max_tokens: int = 8000,
) -> AnalystResult:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Export it before running this command."
        )

    market_dict = _market_dict_payload(cohort.consensus, markets_by_token, midpoints)
    user_payload = build_user_payload(
        cohort=cohort,
        traders=traders,
        market_dict=market_dict,
        top_trades_target=top_trades_target,
    )

    market_dict_text = (
        "MARKET DICTIONARY (slug -> metadata):\n"
        + json.dumps(market_dict, sort_keys=True, separators=(",", ":"))
    )

    client = Anthropic(api_key=api_key)
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=[
            {
                "type": "text",
                "text": SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},
            },
            {
                "type": "text",
                "text": market_dict_text,
                "cache_control": {"type": "ephemeral"},
            },
        ],
        messages=[
            {
                "role": "user",
                "content": json.dumps(user_payload, sort_keys=True, separators=(",", ":")),
            }
        ],
    )

    text = "".join(
        block.text for block in response.content if getattr(block, "type", None) == "text"
    )
    output = _parse_output(text)

    usage = response.usage
    return AnalystResult(
        output=output,
        usage=AnalystUsage(
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
        ),
        raw_text=text,
    )


_JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _parse_output(text: str) -> AnalystOutput:
    candidate = text.strip()
    fenced = _JSON_FENCE.search(candidate)
    if fenced:
        candidate = fenced.group(1)
    else:
        # Strip anything before the first '{' and after the last '}'.
        first = candidate.find("{")
        last = candidate.rfind("}")
        if first != -1 and last != -1 and last > first:
            candidate = candidate[first : last + 1]
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Claude did not return valid JSON. First 200 chars:\n{text[:200]}"
        ) from exc
    try:
        result = AnalystOutput.model_validate(data)
    except ValidationError as exc:
        raise RuntimeError(f"Claude output failed schema validation:\n{exc}") from exc
    if not result.methodology_note:
        result.methodology_note = METHODOLOGY_NOTE_FALLBACK
    if not any("Not financial advice" in c for c in result.caveats):
        result.caveats.append("Not financial advice.")
    return result
