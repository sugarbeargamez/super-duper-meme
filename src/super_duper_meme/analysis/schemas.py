from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

StyleLabel = Literal[
    "concentrated",
    "diversified",
    "sports-heavy",
    "politics-heavy",
    "crypto-heavy",
    "contrarian",
    "momentum",
    "other",
]


class TraderProfile(BaseModel):
    wallet: str
    user_name: str | None = None
    rank: int
    style_label: StyleLabel
    notable_positions: list[str] = Field(default_factory=list)
    one_line_thesis: str


class TopTrade(BaseModel):
    market_slug: str
    market_question: str
    outcome: Literal["YES", "NO"]
    cohort_hold_pct: float
    weighted_score: float
    claude_confidence_pct: float
    confidence_reasoning: str
    current_price: float
    recent_flow_24h: float
    sector: str


class AnalystOutput(BaseModel):
    cohort_headline: str
    cohort_patterns: list[str] = Field(default_factory=list)
    trader_profiles: list[TraderProfile] = Field(default_factory=list)
    top_trades: list[TopTrade] = Field(default_factory=list)
    methodology_note: str
    caveats: list[str] = Field(default_factory=list)


class CohortConsensusEntry(BaseModel):
    market_slug: str
    market_question: str
    condition_id: str
    asset: str
    outcome: str
    sector: str
    holders: int
    cohort_size: int
    hold_rate: float
    weighted_hold: float
    weighted_score: float
    recent_flow: float
    conviction_median: float
    recency_days: float
    holder_wallets: list[str] = Field(default_factory=list)
    current_price: float = 0.0


class CohortContrarianPair(BaseModel):
    market_slug: str
    market_question: str
    yes_holders: list[str]
    no_holders: list[str]


class CohortSummary(BaseModel):
    as_of_utc: str
    period: str
    metric: str
    cohort_size: int
    consensus: list[CohortConsensusEntry]
    contrarian_pairs: list[CohortContrarianPair] = Field(default_factory=list)
    sector_concentration: dict[str, float] = Field(default_factory=dict)
    new_inflows: list[str] = Field(default_factory=list)
    recent_exits: list[str] = Field(default_factory=list)


class TraderRow(BaseModel):
    rank: int
    wallet: str
    user_name: str | None = None
    volume: float
    pnl: float
    portfolio_value: float
    position_count: int


class RunMetadata(BaseModel):
    as_of_utc: str
    period: str
    metric: str
    top: int
    top_trades: int
    model: str
