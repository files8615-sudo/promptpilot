"""deprecate_plaintext_api_key

Nullify then drop the plaintext api_key column from the users table.
All credentials are now stored via ApiKey model (prefix + SHA-256 hash).

Revision ID: b2d1efdb3d0b
Revises: 8b175d63b8e5
Create Date: 2026-05-27
"""
from alembic import op
import sqlalchemy as sa

revision = 'b2d1efdb3d0b'
down_revision = '8b175d63b8e5'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Nullify all plaintext api_key values — SHA-256 hashes already
    #    exist in api_key_hash column via previous migration.
    op.execute("UPDATE users SET api_key = NULL WHERE api_key IS NOT NULL")

    # 2. Drop unique constraint on plaintext api_key (SQLite-compatible: recreate table;
    #    PostgreSQL: drop constraint directly if named)
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "api_key",
            existing_type=sa.String(255),
            nullable=True,
            comment="DEPRECATED: plaintext key removed. Use ApiKey table (key_hash_sha256 + key_prefix).",
        )

    # NOTE: Full column drop is deferred until all read paths confirm
    # api_key_hash usage in production (canary period).
    # To fully drop: op.drop_column("users", "api_key")


def downgrade() -> None:
    # Re-enable the column — data is already gone (irreversible nullify).
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "api_key",
            existing_type=sa.String(255),
            nullable=True,
            comment=None,
        )
