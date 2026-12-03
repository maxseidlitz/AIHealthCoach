"""Inspect a Health Auto Export payload file without printing any health values (plan M2 C8).

Shows per metric: name, units, number of data points, whether it is mapped and whether the
unit is accepted; for workouts only counts. Use it on a real export from Max' device to check
docs/research/hae-format.md (open points 1-2). Never commit real payloads.

Format: https://help.healthyapps.dev/en/health-auto-export/export-format

Usage (from ``server/``)::

    python -m scripts.check_hae_payload <payload.json>
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.ingest.hae import METRIC_MAP, SLEEP_METRIC, SLEEP_UNIT, UNIT_RULES, norm_unit


def describe(body: Any) -> list[str]:
    """Report lines (names, units, counts only) for an HAE payload."""
    data = body.get("data") if isinstance(body, Mapping) else None
    if not isinstance(data, Mapping):
        return ["no 'data' object found"]
    lines: list[str] = []
    metrics = data.get("metrics")
    if isinstance(metrics, list):
        lines.append(f"metrics: {len(metrics)}")
        for metric in metrics:
            if not isinstance(metric, Mapping):
                lines.append("  <malformed metric entry>")
                continue
            name = metric.get("name")
            units = metric.get("units")
            points = metric.get("data")
            count = len(points) if isinstance(points, list) else 0
            if name == SLEEP_METRIC:
                status = "sleep"
                unit_ok = norm_unit(units) == SLEEP_UNIT
                kinds = sorted(
                    {
                        "aggregated" if "totalSleep" in p else "segments"
                        for p in points or []
                        if isinstance(p, Mapping)
                    }
                )
                status += f" ({', '.join(kinds) or 'empty'})"
            elif isinstance(name, str) and name in METRIC_MAP:
                status = f"-> {METRIC_MAP[name]}"
                unit_ok = norm_unit(units) in UNIT_RULES[METRIC_MAP[name]]
            else:
                status = "unmapped (ignored)"
                unit_ok = True
            unit_note = "" if unit_ok else "  UNIT NOT ACCEPTED"
            lines.append(
                f"  {name!s:<32} units={units!s:<14} points={count:<6} {status}{unit_note}"
            )
    workouts = data.get("workouts")
    if isinstance(workouts, list):
        with_id = sum(1 for w in workouts if isinstance(w, Mapping) and w.get("id"))
        lines.append(
            f"workouts: {len(workouts)} (with id: {with_id}, without id: {len(workouts) - with_id})"
        )
    others = sorted(k for k in data if k not in ("metrics", "workouts"))
    for key in others:
        value = data[key]
        size = len(value) if isinstance(value, list) else 0
        lines.append(f"{key}: {size} (ignored)")
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("payload", type=Path, help="HAE JSON file")
    args = parser.parse_args(argv)
    try:
        body = json.loads(args.payload.read_bytes())
    except (OSError, ValueError) as exc:
        print(f"cannot read payload: {type(exc).__name__}", file=sys.stderr)
        return 1
    print("\n".join(describe(body)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
