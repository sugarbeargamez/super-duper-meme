from __future__ import annotations

import json
from typing import Any

from super_duper_meme.analysis.schemas import (
    AnalystOutput,
    CohortSummary,
    RunMetadata,
    TraderRow,
)


def render_json(
    *,
    output: AnalystOutput,
    cohort: CohortSummary,
    traders: list[TraderRow],
    metadata: RunMetadata,
) -> str:
    payload: dict[str, Any] = {
        "metadata": metadata.model_dump(),
        "traders": [t.model_dump() for t in traders],
        "cohort": cohort.model_dump(),
        "analyst": output.model_dump(),
    }
    return json.dumps(payload, indent=2, sort_keys=True)
