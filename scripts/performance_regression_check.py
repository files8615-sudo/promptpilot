#!/usr/bin/env python3
"""Compare k6 summary JSON files for bounded CI performance regression checks."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PerformanceMetrics:
    p95_ms: float
    error_rate: float


class SummaryError(ValueError):
    """Raised when a summary does not contain the required metrics."""


def _load_summary(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError as exc:
        raise SummaryError(f"summary file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise SummaryError(f"summary file is not valid JSON: {path}") from exc

    if not isinstance(data, dict):
        raise SummaryError(f"summary file must contain a JSON object: {path}")
    return data


def _metric_value(summary: dict[str, Any], metric: str, keys: tuple[str, ...]) -> float:
    metrics = summary.get("metrics")
    if not isinstance(metrics, dict) or metric not in metrics:
        raise SummaryError(f"missing metric: {metric}")

    metric_obj = metrics[metric]
    if not isinstance(metric_obj, dict):
        raise SummaryError(f"metric must be an object: {metric}")

    for key in keys:
        value = metric_obj.get(key)
        if isinstance(value, (int, float)):
            return float(value)

    values = metric_obj.get("values")
    if isinstance(values, dict):
        for key in keys:
            value = values.get(key)
            if isinstance(value, (int, float)):
                return float(value)

    raise SummaryError(f"missing {metric} value for any of: {', '.join(keys)}")


def extract_metrics(summary: dict[str, Any]) -> PerformanceMetrics:
    return PerformanceMetrics(
        p95_ms=_metric_value(summary, "http_req_duration", ("p(95)", "p95")),
        error_rate=_metric_value(summary, "http_req_failed", ("rate", "value")),
    )


def compare_summaries(
    current: dict[str, Any],
    baseline: dict[str, Any],
    max_p95_increase_pct: float,
    max_error_rate: float,
) -> list[str]:
    current_metrics = extract_metrics(current)
    baseline_metrics = extract_metrics(baseline)

    failures: list[str] = []
    if baseline_metrics.p95_ms <= 0:
        raise SummaryError("baseline p95 must be greater than zero")

    p95_increase_pct = ((current_metrics.p95_ms - baseline_metrics.p95_ms) / baseline_metrics.p95_ms) * 100.0
    if p95_increase_pct > max_p95_increase_pct:
        failures.append(
            "p95 latency regression: "
            f"current={current_metrics.p95_ms:.2f}ms baseline={baseline_metrics.p95_ms:.2f}ms "
            f"increase={p95_increase_pct:.2f}% limit={max_p95_increase_pct:.2f}%"
        )

    if current_metrics.error_rate > max_error_rate:
        failures.append(
            "error rate too high: "
            f"current={current_metrics.error_rate:.4f} limit={max_error_rate:.4f}"
        )

    return failures


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current", required=True, type=Path, help="Current k6 summary JSON path.")
    parser.add_argument("--baseline", required=True, type=Path, help="Baseline k6 summary JSON path.")
    parser.add_argument(
        "--max-p95-increase-pct",
        type=float,
        default=20.0,
        help="Allowed p95 increase relative to baseline. Default: 20.0.",
    )
    parser.add_argument(
        "--max-error-rate",
        type=float,
        default=0.01,
        help="Maximum allowed current http_req_failed rate. Default: 0.01.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        failures = compare_summaries(
            current=_load_summary(args.current),
            baseline=_load_summary(args.baseline),
            max_p95_increase_pct=args.max_p95_increase_pct,
            max_error_rate=args.max_error_rate,
        )
    except SummaryError as exc:
        print(f"performance regression check could not run: {exc}", file=sys.stderr)
        return 2

    if failures:
        print("Performance regression check failed:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print("Performance regression check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
