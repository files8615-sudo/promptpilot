"""Add cost ledger request idempotency constraint.

Revision ID: 0009_cost_ledger_request_idempotency
Revises: 0008_add_prompt_feedback
Create Date: 2026-05-01
"""

from alembic import op


revision = "0009_cost_ledger_request_idempotency"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_cost_ledger_org_request",
        "cost_ledger",
        ["org_id", "request_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_cost_ledger_org_request",
        "cost_ledger",
        type_="unique",
    )
