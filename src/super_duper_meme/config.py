from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

Period = Literal["day", "week", "month", "all"]
Metric = Literal["pnl", "volume"]

DEFAULT_MODEL = "claude-sonnet-4-6"
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "super-duper-meme"
DEFAULT_OUTPUT_DIR = Path("./reports")

PERIOD_TO_DAYS: dict[Period, int | None] = {
    "day": 1,
    "week": 7,
    "month": 30,
    "all": None,
}

PERIOD_TO_WINDOW: dict[Period, str] = {
    "day": "1d",
    "week": "7d",
    "month": "30d",
    "all": "all",
}

CACHE_TTL_SECONDS = {
    "leaderboard": 300,
    "positions": 120,
    "activity": 60,
    "closedpositions": 120,
    "markets": 3600,
    "midpoint": 30,
}


@dataclass
class Settings:
    top: int = 20
    period: Period = "week"
    metric: Metric = "pnl"
    top_trades: int = 10
    model: str = DEFAULT_MODEL
    output_dir: Path = field(default_factory=lambda: DEFAULT_OUTPUT_DIR)
    cache_dir: Path = field(default_factory=lambda: DEFAULT_CACHE_DIR)
    no_cache: bool = False
    stdout: bool = False
    json_only: bool = False
    verbose: bool = False
