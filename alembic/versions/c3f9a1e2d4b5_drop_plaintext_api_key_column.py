"""drop_plaintext_api_key_column

Permanently drop the deprecated plaintext api_key column from users table.
All API key lookups now use the ApiKey table (key_prefix + key_hash_sha256).
The column was nullified in migration b2d1efdb3d0b — this completes the removal.

Security: Dropping the column eliminates the risk of plaintext key exposure
via SQL injection, DB dumps, or accidental SELECT *.

Revision ID: c3f9a1e2d4b5
Revises: b2d1efdb3d0b
Create Date: 2026-05-30

Pre-conditions before running this migration:
  1. Confirm zero reads of users.api_key in application logs for >= 7 days.
  2. Confirm all API key lookups route through the ApiKey table.
  3. Take a DB backup before applying.
"""
from alembic import op
import sqlalchemy as sa

revision = 'c3f9a1e2d4b5'
down_revision = 'b2d1efdb3d0b'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Verify the column is fully nullified before dropping.
    # If any non-NULL rows remain, the migration aborts safely.
    conn = op.get_bind()
    result = conn.execute(
        sa.text("SELECT COUNT(*) FROM users WHERE api_key IS NOT NULL")
    ).scalar()
    if result and result > 0:
        raise RuntimeError(
            f"Cannot drop users.api_key: {result} row(s) still have non-NULL values. "
            "Run migration b2d1efdb3d0b first and verify all rows are NULL."
        )

    with op.batch_alter_table("users") as batch_op:
        # Drop the unique index on api_key if it still exists (PostgreSQL)
        try:
            batch_op.drop_index("ix_users_api_key")
        except Exception:
            pass  # Index may not exist — safe to ignore

        batch_op.drop_column("api_key")


def downgrade() -> None:
    # Re-add the column as nullable with no data (data is permanently gone).
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column(
                "api_key",
                sa.String(255),
                nullable=True,
                comment="RESTORED by downgrade — column was dropped. No data recovered.",
            )
        )
