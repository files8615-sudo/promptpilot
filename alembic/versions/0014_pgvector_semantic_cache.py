"""pgvector semantic cache: vector columns + HNSW indexes

Revision ID: 0014
Revises: 0013
Create Date: 2026-05-02 21:30:00.000000

This migration:
1. Enables the pgvector extension on Supabase
2. Creates the semantic_cache_entries table with vector(384) column + HNSW index
3. Adds embedding_vec column to memory_entries for vector search
4. Creates HNSW index on memory_entries.embedding_vec

This replaces O(n) in-process cosine similarity with sub-10ms database-side ANN search.
"""

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa


def upgrade():
    conn = op.get_bind()
    dialect = conn.dialect.name

    if dialect != "postgresql":
        # pgvector is PostgreSQL-only; skip for sqlite dev environments
        return

    # ── 1. Enable pgvector extension ─────────────────────────────
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # ── 2. Create semantic_cache_entries table ────────────────────
    # Check if table already exists (idempotency)
    inspector = sa.inspect(conn)
    if "semantic_cache_entries" not in inspector.get_table_names():
        op.execute("""
            CREATE TABLE semantic_cache_entries (
                id SERIAL PRIMARY KEY,
                org_id INTEGER NOT NULL,
                mode VARCHAR(32) NOT NULL DEFAULT 'auto',
                prompt_hash VARCHAR(16) NOT NULL,
                prompt TEXT NOT NULL,
                response JSONB NOT NULL,
                embedding vector(384) NOT NULL,
                task_type VARCHAR(32) DEFAULT 'general',
                output_format VARCHAR(64) DEFAULT '',
                created_at TIMESTAMP DEFAULT NOW(),
                UNIQUE(org_id, mode, prompt_hash)
            )
        """)

        # HNSW index for fast ANN cosine search
        op.execute("""
            CREATE INDEX IF NOT EXISTS idx_sem_cache_embedding_hnsw
            ON semantic_cache_entries
            USING hnsw (embedding vector_cosine_ops)
            WITH (m = 16, ef_construction = 64)
        """)

        # B-tree index for org+mode filtering
        op.execute("""
            CREATE INDEX IF NOT EXISTS idx_sem_cache_org_mode
            ON semantic_cache_entries (org_id, mode)
        """)

    # ── 3. Add embedding_vec to memory_entries ────────────────────
    existing_columns = [c["name"] for c in inspector.get_columns("memory_entries")]
    if "embedding_vec" not in existing_columns:
        op.execute("""
            ALTER TABLE memory_entries
            ADD COLUMN embedding_vec vector(384)
        """)

        op.execute("""
            CREATE INDEX IF NOT EXISTS idx_memory_embedding_hnsw
            ON memory_entries
            USING hnsw (embedding_vec vector_cosine_ops)
            WITH (m = 16, ef_construction = 64)
        """)


def downgrade():
    conn = op.get_bind()
    dialect = conn.dialect.name

    if dialect != "postgresql":
        return

    # Drop the HNSW indexes first
    op.execute("DROP INDEX IF EXISTS idx_memory_embedding_hnsw")
    op.execute("DROP INDEX IF EXISTS idx_sem_cache_embedding_hnsw")
    op.execute("DROP INDEX IF EXISTS idx_sem_cache_org_mode")

    # Remove vector column from memory_entries
    op.execute("ALTER TABLE memory_entries DROP COLUMN IF EXISTS embedding_vec")

    # Drop the semantic cache table
    op.execute("DROP TABLE IF EXISTS semantic_cache_entries")

    # Don't drop the extension -- other tables may depend on it
