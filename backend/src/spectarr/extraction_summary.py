"""Bounded copies of extraction payloads for views that show many runs."""
from __future__ import annotations

import json
from typing import Any


# Chromatogram previews and DIA window lists reach hundreds of kilobytes per
# result. Counts, ranges, and other scalar observations stay far below this.
VALUE_LIMIT = 2_000


def summarize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep small values and replace each large one with null, preserving its key."""
    summary: dict[str, Any] = {}
    for key, value in payload.items():
        if len(json.dumps(value)) <= VALUE_LIMIT:
            summary[key] = value
        else:
            summary[key] = summarize_payload(value) if isinstance(value, dict) else None
    return summary
