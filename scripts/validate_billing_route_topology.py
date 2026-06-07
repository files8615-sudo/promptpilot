from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.routing import APIRoute  # noqa: E402

from api import app  # noqa: E402


EXPECTED_CANONICAL = {
    ("/api/billing/plans", "GET"),
    ("/api/billing/checkout-session", "POST"),
    ("/api/billing/webhook/stripe", "POST"),
    ("/api/billing/webhook/razorpay", "POST"),
    ("/api/billing/reconcile", "POST"),
}

EXPECTED_LEGACY_COMPAT = {
    ("/billing/plans", "GET"),
}


@dataclass(frozen=True)
class RouteEntry:
    path: str
    method: str
    name: str
    include_in_schema: bool


def iter_route_entries() -> Iterable[RouteEntry]:
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(route.methods or set()):
            if method in {"HEAD", "OPTIONS"}:
                continue
            yield RouteEntry(
                path=route.path,
                method=method,
                name=route.name,
                include_in_schema=route.include_in_schema,
            )


def billing_route_entries() -> list[RouteEntry]:
    return [
        entry
        for entry in iter_route_entries()
        if entry.path.startswith("/api/billing") or entry.path.startswith("/billing")
    ]


def validate_billing_topology() -> list[str]:
    errors: list[str] = []
    entries = billing_route_entries()
    key_counts = Counter((entry.path, entry.method) for entry in entries)
    duplicates = sorted(key for key, count in key_counts.items() if count > 1)
    if duplicates:
        errors.append(f"duplicate billing route keys: {duplicates}")

    canonical = {(entry.path, entry.method) for entry in entries if entry.path.startswith("/api/billing")}
    if canonical != EXPECTED_CANONICAL:
        errors.append(
            "canonical billing route snapshot mismatch: "
            f"expected={sorted(EXPECTED_CANONICAL)} actual={sorted(canonical)}"
        )

    legacy = {(entry.path, entry.method) for entry in entries if entry.path.startswith("/billing")}
    if legacy != EXPECTED_LEGACY_COMPAT:
        errors.append(
            "legacy billing compatibility route mismatch: "
            f"expected={sorted(EXPECTED_LEGACY_COMPAT)} actual={sorted(legacy)}"
        )

    schema_paths = set(app.openapi().get("paths", {}))
    if not {path for path, _ in EXPECTED_CANONICAL}.issubset(schema_paths):
        errors.append("OpenAPI is missing one or more canonical /api/billing paths")
    leaked_legacy = sorted(path for path in schema_paths if path.startswith("/billing"))
    if leaked_legacy:
        errors.append(f"legacy billing paths leaked into OpenAPI: {leaked_legacy}")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Dump and validate FastAPI billing routes.")
    parser.add_argument("--json", action="store_true", help="Print billing route entries as JSON.")
    args = parser.parse_args()

    entries = billing_route_entries()
    errors = validate_billing_topology()

    if args.json:
        print(json.dumps([asdict(entry) for entry in entries], indent=2, sort_keys=True))
    else:
        for entry in entries:
            schema = "schema" if entry.include_in_schema else "hidden"
            print(f"{entry.method:6} {entry.path:36} {schema:6} {entry.name}")

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1

    print("OK: billing route topology is normalized")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
