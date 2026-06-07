import json
from pathlib import Path

from scripts.performance_regression_check import compare_summaries, extract_metrics, main


TEST_DIR = Path(__file__).resolve().parent


def summary(p95_ms=100.0, error_rate=0.0):
    return {
        "metrics": {
            "http_req_duration": {"values": {"p(95)": p95_ms}},
            "http_req_failed": {"values": {"rate": error_rate}},
        }
    }


def write_summary(path: Path, payload: dict):
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_extract_metrics_from_k6_summary_shape():
    metrics = extract_metrics(summary(p95_ms=123.4, error_rate=0.005))

    assert metrics.p95_ms == 123.4
    assert metrics.error_rate == 0.005


def test_compare_summaries_passes_inside_thresholds():
    failures = compare_summaries(
        current=summary(p95_ms=115.0, error_rate=0.009),
        baseline=summary(p95_ms=100.0, error_rate=0.0),
        max_p95_increase_pct=20.0,
        max_error_rate=0.01,
    )

    assert failures == []


def test_compare_summaries_fails_p95_regression():
    failures = compare_summaries(
        current=summary(p95_ms=130.0, error_rate=0.0),
        baseline=summary(p95_ms=100.0, error_rate=0.0),
        max_p95_increase_pct=20.0,
        max_error_rate=0.01,
    )

    assert failures == [
        "p95 latency regression: current=130.00ms baseline=100.00ms increase=30.00% limit=20.00%"
    ]


def test_compare_summaries_fails_error_rate_threshold():
    failures = compare_summaries(
        current=summary(p95_ms=100.0, error_rate=0.02),
        baseline=summary(p95_ms=100.0, error_rate=0.0),
        max_p95_increase_pct=20.0,
        max_error_rate=0.01,
    )

    assert failures == ["error rate too high: current=0.0200 limit=0.0100"]


def test_cli_returns_failure_for_regression():
    baseline = TEST_DIR / "ci_perf_baseline.tmp.json"
    current = TEST_DIR / "ci_perf_current.tmp.json"
    try:
        write_summary(baseline, summary(p95_ms=100.0, error_rate=0.0))
        write_summary(current, summary(p95_ms=140.0, error_rate=0.0))

        rc = main(
            [
                "--current",
                str(current),
                "--baseline",
                str(baseline),
                "--max-p95-increase-pct",
                "20",
                "--max-error-rate",
                "0.01",
            ]
        )

        assert rc == 1
    finally:
        baseline.unlink(missing_ok=True)
        current.unlink(missing_ok=True)


def test_cli_returns_usage_error_for_missing_metric():
    baseline = TEST_DIR / "ci_perf_baseline.tmp.json"
    current = TEST_DIR / "ci_perf_current.tmp.json"
    try:
        write_summary(baseline, summary())
        write_summary(current, {"metrics": {}})

        rc = main(["--current", str(current), "--baseline", str(baseline)])

        assert rc == 2
    finally:
        baseline.unlink(missing_ok=True)
        current.unlink(missing_ok=True)
