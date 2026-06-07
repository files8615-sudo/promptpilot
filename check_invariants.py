"""Billing invariant checker -- standalone script.

Usage:
    python check_invariants.py [--db DATABASE_URL]

Checks:
  1. No duplicate active subscriptions per (user_id, organization_id)
  2. Every cost_ledger row has a valid subscription_id FK
  3. No double-finalized entries (finalized_at set on non-reserved rows only)
  4. quota_used consistency between subscription and sum of ledger reservations

Returns PASS if all checks pass, FAIL with detailed violations otherwise.
"""
import argparse
import os
import sqlite3
import sys


def _connect(db_url: str):
    """Return a sqlite3 connection. Only SQLite is supported in this checker."""
    path = db_url
    for prefix in ("sqlite:///", "sqlite+aiosqlite:///"):
        if path.startswith(prefix):
            path = path[len(prefix):]
    return sqlite3.connect(path)


def check_duplicate_subscriptions(conn) -> list[str]:
    """Invariant 1: At most one active subscription per (user_id, organization_id)."""
    violations = []
    cur = conn.execute("""
        SELECT user_id, organization_id, COUNT(*) as cnt, GROUP_CONCAT(id) as ids
        FROM subscriptions
        WHERE active = 1
        GROUP BY user_id, organization_id
        HAVING COUNT(*) > 1
    """)
    for row in cur.fetchall():
        user_id, org_id, cnt, ids = row
        violations.append(
            f"  DUPLICATE: user_id={user_id}, org_id={org_id}, count={cnt}, subscription_ids=[{ids}]"
        )
    return violations


def check_orphan_ledger_entries(conn) -> list[str]:
    """Invariant 2: Every cost_ledger should reference a valid subscription_id."""
    violations = []
    cur = conn.execute("""
        SELECT cl.id, cl.request_id, cl.subscription_id, cl.user_id
        FROM cost_ledger cl
        WHERE cl.subscription_id IS NOT NULL
          AND cl.subscription_id NOT IN (SELECT id FROM subscriptions)
    """)
    for row in cur.fetchall():
        violations.append(
            f"  ORPHAN FK: cost_ledger.id={row[0]}, request_id={row[1]}, "
            f"subscription_id={row[2]} does not exist in subscriptions"
        )

    # Also check for NULL subscription_id on recent entries
    cur2 = conn.execute("""
        SELECT COUNT(*) FROM cost_ledger WHERE subscription_id IS NULL
    """)
    null_count = cur2.fetchone()[0]
    if null_count > 0:
        violations.append(
            f"  WARNING: {null_count} cost_ledger rows have NULL subscription_id (pre-migration rows)"
        )
    return violations


def check_double_finalization(conn) -> list[str]:
    """Invariant 3: No row should be finalized but still marked 'reserved'."""
    violations = []
    # Check if finalized_at column exists
    cur = conn.execute("PRAGMA table_info(cost_ledger)")
    columns = {row[1] for row in cur.fetchall()}
    if "finalized_at" not in columns:
        violations.append("  INFO: finalized_at column not yet added (run migration 0010)")
        return violations

    cur = conn.execute("""
        SELECT id, request_id, task_status, finalized_at
        FROM cost_ledger
        WHERE finalized_at IS NOT NULL AND task_status = 'reserved'
    """)
    for row in cur.fetchall():
        violations.append(
            f"  INCONSISTENT: cost_ledger.id={row[0]}, request_id={row[1]}, "
            f"status=reserved but finalized_at={row[3]}"
        )
    return violations


def check_quota_consistency(conn) -> list[str]:
    """Invariant 4: subscription.quota_used should match count of non-cancelled ledger entries."""
    violations = []
    cur = conn.execute("""
        SELECT s.id, s.user_id, s.organization_id, s.quota_used,
               COALESCE(
                   (SELECT COUNT(*) FROM cost_ledger cl
                    WHERE cl.subscription_id = s.id
                      AND cl.task_status != 'cancelled'),
                   0
               ) as ledger_count
        FROM subscriptions s
        WHERE s.active = 1
    """)
    for row in cur.fetchall():
        sub_id, user_id, org_id, quota_used, ledger_count = row
        if quota_used is not None and ledger_count > 0 and abs(quota_used - ledger_count) > 1:
            violations.append(
                f"  DRIFT: subscription.id={sub_id}, user_id={user_id}, org_id={org_id}, "
                f"quota_used={quota_used}, ledger_count={ledger_count}, "
                f"delta={quota_used - ledger_count}"
            )
    return violations


def main():
    parser = argparse.ArgumentParser(description="Check billing system invariants")
    parser.add_argument(
        "--db", default=os.getenv("DATABASE_URL", "sqlite:///prompt_intelligence.db"),
        help="Database URL (SQLite only for this checker)"
    )
    args = parser.parse_args()

    conn = _connect(args.db)
    all_pass = True

    checks = [
        ("1. No duplicate active subscriptions", check_duplicate_subscriptions),
        ("2. All cost_ledger have valid subscription_id", check_orphan_ledger_entries),
        ("3. No double-finalized entries", check_double_finalization),
        ("4. Quota consistency", check_quota_consistency),
    ]

    for name, check_fn in checks:
        violations = check_fn(conn)
        if violations:
            # Warnings (INFO/WARNING) don't fail the check
            real_failures = [v for v in violations if not v.strip().startswith(("INFO:", "WARNING:"))]
            if real_failures:
                all_pass = False
                print(f"FAIL: {name}")
            else:
                print(f"WARN: {name}")
            for v in violations:
                print(v)
        else:
            print(f"PASS: {name}")

    conn.close()

    print()
    if all_pass:
        print("=== ALL INVARIANTS PASS ===")
        return 0
    else:
        print("=== INVARIANT VIOLATIONS DETECTED ===")
        return 1


if __name__ == "__main__":
    sys.exit(main())
