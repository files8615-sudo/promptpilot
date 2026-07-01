"""
services/prompt_versioning.py
================================
LT-16: Prompt versioning — tracks every saved prompt with full version history.

Why prompt versioning?
-----------------------
Users iterate on prompts repeatedly. Without versioning:
  - Edits are destructive — there is no undo
  - No way to compare "before" vs "after" optimization
  - Compliance: no audit trail of what was submitted to the LLM

With versioning:
  - Every save creates a new immutable version row
  - The `current_version` field on the prompt tracks the HEAD
  - Users can fork any past version into a new prompt
  - Diff API computes token-level delta between any two versions

Database schema
---------------
The PromptVersion model adds a new table. The existing prompt concept lives in
UsageRecord or a user-defined SavedPrompt. This service adds the versioning
layer on top.

The PromptTemplate model is a new top-level saved prompt with versions.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, Boolean, select
from sqlalchemy.orm import relationship
from database.models import Base, AsyncSessionLocal

logger = logging.getLogger(__name__)


# ── ORM Models ────────────────────────────────────────────────────────────────

class PromptTemplate(Base):
    """
    A saved, named prompt template owned by a user.
    Has many PromptVersions.
    """
    __tablename__ = "prompt_templates"

    id              = Column(Integer, primary_key=True, index=True)
    user_id         = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name            = Column(String(255), nullable=False)
    description     = Column(Text, default="")
    current_version = Column(Integer, default=1, nullable=False)
    is_public       = Column(Boolean, default=False)
    created_at      = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at      = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    versions = relationship("PromptVersion", back_populates="template", cascade="all, delete-orphan")


class PromptVersion(Base):
    """
    Immutable snapshot of a PromptTemplate at a specific version number.
    Never updated after creation — only new versions are appended.
    """
    __tablename__ = "prompt_versions"

    id              = Column(Integer, primary_key=True, index=True)
    template_id     = Column(Integer, ForeignKey("prompt_templates.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number  = Column(Integer, nullable=False)
    content         = Column(Text, nullable=False)
    content_hash    = Column(String(64), nullable=False)   # SHA-256 for dedup / integrity
    commit_message  = Column(String(500), default="")
    created_at      = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    created_by      = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    template = relationship("PromptTemplate", back_populates="versions")


# ── Service functions ─────────────────────────────────────────────────────────

def _content_hash(content: str) -> str:
    """SHA-256 hash of content for deduplication and integrity."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


async def create_template(
    user_id: int,
    name: str,
    initial_content: str,
    description: str = "",
    commit_message: str = "Initial version",
) -> PromptTemplate:
    """Create a new PromptTemplate with its first version."""
    async with AsyncSessionLocal() as db:
        async with db.begin():
            template = PromptTemplate(
                user_id=user_id,
                name=name,
                description=description,
                current_version=1,
            )
            db.add(template)
            await db.flush()  # populate template.id

            version = PromptVersion(
                template_id=template.id,
                version_number=1,
                content=initial_content,
                content_hash=_content_hash(initial_content),
                commit_message=commit_message,
                created_by=user_id,
            )
            db.add(version)

        await db.refresh(template)
        return template


async def save_version(
    template_id: int,
    user_id: int,
    new_content: str,
    commit_message: str = "",
) -> PromptVersion:
    """
    Save a new version of an existing PromptTemplate.

    Deduplication: if the content hash matches the current version,
    no new row is created — the existing version is returned.
    """
    async with AsyncSessionLocal() as db:
        async with db.begin():
            template = await db.get(PromptTemplate, template_id)
            if template is None:
                raise ValueError(f"PromptTemplate {template_id} not found")

            new_hash = _content_hash(new_content)

            # Check for deduplication
            result = await db.execute(
                select(PromptVersion).where(
                    PromptVersion.template_id == template_id,
                    PromptVersion.version_number == template.current_version,
                )
            )
            current = result.scalar_one_or_none()
            if current and current.content_hash == new_hash:
                logger.debug("prompt_versioning: content unchanged; skipping new version for template %d", template_id)
                return current

            # Create new version
            next_version = template.current_version + 1
            version = PromptVersion(
                template_id=template_id,
                version_number=next_version,
                content=new_content,
                content_hash=new_hash,
                commit_message=commit_message or f"Version {next_version}",
                created_by=user_id,
            )
            db.add(version)
            template.current_version = next_version
            template.updated_at = datetime.now(timezone.utc)

        await db.refresh(version)
        logger.info("prompt_versioning: saved v%d for template %d", next_version, template_id)
        return version


async def list_versions(template_id: int) -> list[PromptVersion]:
    """Return all versions of a template, newest first."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(PromptVersion)
            .where(PromptVersion.template_id == template_id)
            .order_by(PromptVersion.version_number.desc())
        )
        return list(result.scalars().all())


async def get_version(template_id: int, version_number: int) -> Optional[PromptVersion]:
    """Retrieve a specific version by number."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(PromptVersion).where(
                PromptVersion.template_id == template_id,
                PromptVersion.version_number == version_number,
            )
        )
        return result.scalar_one_or_none()


async def diff_versions(
    template_id: int,
    version_a: int,
    version_b: int,
) -> dict:
    """
    Compute a simple line-level diff between two versions.
    Returns unified diff as a list of change lines.
    """
    import difflib

    v_a = await get_version(template_id, version_a)
    v_b = await get_version(template_id, version_b)

    if v_a is None or v_b is None:
        raise ValueError(f"One or both versions not found: v{version_a}, v{version_b}")

    diff = list(difflib.unified_diff(
        v_a.content.splitlines(keepends=True),
        v_b.content.splitlines(keepends=True),
        fromfile=f"v{version_a}",
        tofile=f"v{version_b}",
    ))

    return {
        "template_id": template_id,
        "from_version": version_a,
        "to_version": version_b,
        "diff": diff,
        "changed": bool(diff),
    }
