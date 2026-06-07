"""add_starter_plan_india_pricing

Adds the STARTER plan (₹99/mo, 500 msgs) and updates PRO/TEAM prices
to the India-native pricing ladder:
  STARTER  ₹99   (new)
  PRO      ₹599  (was ₹830)
  TEAM     ₹1,999 (was ₹2,075)

Revision ID: d7e2f3a1b8c9
Revises: c3f9a1e2d4b5
Create Date: 2026-06-01
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision = 'd7e2f3a1b8c9'
down_revision = 'c3f9a1e2d4b5'
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # 1. Insert STARTER plan if it doesn't exist
    conn.execute(text("""
        INSERT INTO plans (code, name, monthly_prompt_limit, max_workspaces, price_inr, active)
        VALUES ('starter', 'Starter', 500, 1, 99.00, true)
        ON CONFLICT (code) DO UPDATE SET
            name                 = EXCLUDED.name,
            monthly_prompt_limit = EXCLUDED.monthly_prompt_limit,
            price_inr            = EXCLUDED.price_inr,
            active               = EXCLUDED.active
    """))

    # 2. Update PRO price from ₹830 → ₹599
    conn.execute(text("""
        UPDATE plans SET price_inr = 599.00
        WHERE code = 'pro'
    """))

    # 3. Update TEAM price from ₹2,075 → ₹1,999
    conn.execute(text("""
        UPDATE plans SET price_inr = 1999.00
        WHERE code = 'team'
    """))

    # 4. Update FREE monthly_prompt_limit from 100 → 50
    conn.execute(text("""
        UPDATE plans SET monthly_prompt_limit = 50
        WHERE code = 'free'
    """))


def downgrade() -> None:
    conn = op.get_bind()

    # Revert PRO and TEAM prices
    conn.execute(text("UPDATE plans SET price_inr = 830.00  WHERE code = 'pro'"))
    conn.execute(text("UPDATE plans SET price_inr = 2075.00 WHERE code = 'team'"))
    conn.execute(text("UPDATE plans SET price_inr = 0.00    WHERE code = 'starter'"))
    conn.execute(text("UPDATE plans SET monthly_prompt_limit = 100 WHERE code = 'free'"))
    # Note: does not delete the starter plan row to avoid FK violations
