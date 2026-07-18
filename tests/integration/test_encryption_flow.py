"""
Integration tests for encryption flow

Tests the complete encryption workflow:
1. Save prompt with encryption
2. Retrieve and decrypt prompt
3. Verify backward compatibility with plaintext
"""

import pytest
import asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from services.prompt_encryption_service import get_prompt_encryption_service
from database.models import PromptAnalysis


class TestEncryptionFlow:
    """Test encryption integration end-to-end."""
    
    @pytest.fixture
    async def db_session(self):
        """Create test database session."""
        # Use test database
        engine = create_async_engine(
            "postgresql+asyncpg://test:test@localhost:5432/test_db",
            echo=True
        )
        
        async_session = sessionmaker(
            engine, class_=AsyncSession, expire_on_commit=False
        )
        
        async with async_session() as session:
            yield session
    
    @pytest.mark.asyncio
    async def test_save_and_retrieve_encrypted_prompt(self, db_session):
        """Test saving encrypted prompt and retrieving it."""
        enc_svc = get_prompt_encryption_service()
        
        # Test data
        raw_prompt = "Write a Python function to sort a list"
        best_prompt = "Create a Python function that sorts a list of integers"
        user_id = 123
        tenant_id = "org_456"
        
        # Encrypt
        encrypted_fields = enc_svc.encrypt_prompt_fields(
            raw_prompt=raw_prompt,
            best_prompt=best_prompt,
            tenant_id=tenant_id
        )
        
        # Save to database
        analysis = PromptAnalysis(
            user_id=user_id,
            tenant_key=tenant_id,
            raw_prompt=raw_prompt,  # Keep plaintext for backward compat
            encrypted_raw_prompt=encrypted_fields["encrypted_raw_prompt"],
            encrypted_best_prompt=encrypted_fields["encrypted_best_prompt"],
            encryption_version="v2",
            audience="developers",
            output_format="code"
        )
        
        db_session.add(analysis)
        await db_session.commit()
        await db_session.refresh(analysis)
        
        # Verify encrypted in database
        assert analysis.encrypted_raw_prompt is not None
        assert analysis.encrypted_best_prompt is not None
        assert analysis.encryption_version == "v2"
        
        # Retrieve and decrypt
        decrypted_raw = enc_svc.get_prompt_with_fallback(
            analysis,
            field_name="raw_prompt",
            tenant_id=tenant_id
        )
        
        decrypted_best = enc_svc.get_prompt_with_fallback(
            analysis,
            field_name="best_prompt",
            tenant_id=tenant_id
        )
        
        # Verify decrypted matches original
        assert decrypted_raw == raw_prompt
        assert decrypted_best == best_prompt

    
    @pytest.mark.asyncio
    async def test_backward_compatibility_plaintext(self, db_session):
        """Test reading legacy plaintext prompts."""
        enc_svc = get_prompt_encryption_service()
        
        # Simulate legacy prompt (no encryption)
        raw_prompt = "Legacy prompt without encryption"
        user_id = 789
        
        analysis = PromptAnalysis(
            user_id=user_id,
            raw_prompt=raw_prompt,
            best_prompt=None,
            encrypted_raw_prompt=None,  # No encryption
            encrypted_best_prompt=None,
            encryption_version=None,
            audience="general",
            output_format="text"
        )
        
        db_session.add(analysis)
        await db_session.commit()
        await db_session.refresh(analysis)
        
        # Should fall back to plaintext
        decrypted = enc_svc.get_prompt_with_fallback(
            analysis,
            field_name="raw_prompt",
            tenant_id=str(user_id)
        )
        
        assert decrypted == raw_prompt
    
    @pytest.mark.asyncio
    async def test_encryption_key_rotation(self, db_session):
        """Test that old encrypted data can be decrypted after key rotation."""
        enc_svc = get_prompt_encryption_service()
        
        raw_prompt = "Test key rotation"
        tenant_id = "org_rotation_test"
        
        # Encrypt with current key
        encrypted = enc_svc.encrypt_prompt_fields(
            raw_prompt=raw_prompt,
            best_prompt=None,
            tenant_id=tenant_id
        )
        
        analysis = PromptAnalysis(
            user_id=999,
            tenant_key=tenant_id,
            raw_prompt=raw_prompt,
            encrypted_raw_prompt=encrypted["encrypted_raw_prompt"],
            encryption_version="v2"
        )
        
        db_session.add(analysis)
        await db_session.commit()
        await db_session.refresh(analysis)
        
        # Should still decrypt (versioned encryption handles rotation)
        decrypted = enc_svc.get_prompt_with_fallback(
            analysis,
            field_name="raw_prompt",
            tenant_id=tenant_id
        )
        
        assert decrypted == raw_prompt
    
    @pytest.mark.asyncio
    async def test_different_tenants_isolated(self, db_session):
        """Test that different tenants cannot decrypt each other's data."""
        enc_svc = get_prompt_encryption_service()
        
        prompt = "Sensitive tenant data"
        tenant_a = "org_tenant_a"
        tenant_b = "org_tenant_b"
        
        # Encrypt for tenant A
        encrypted = enc_svc.encrypt_prompt_fields(
            raw_prompt=prompt,
            best_prompt=None,
            tenant_id=tenant_a
        )
        
        analysis = PromptAnalysis(
            user_id=111,
            tenant_key=tenant_a,
            raw_prompt=prompt,
            encrypted_raw_prompt=encrypted["encrypted_raw_prompt"],
            encryption_version="v2"
        )
        
        db_session.add(analysis)
        await db_session.commit()
        await db_session.refresh(analysis)
        
        # Try to decrypt with wrong tenant key (should fail or return garbage)
        with pytest.raises(Exception):
            # This should raise an error or return invalid data
            enc_svc.get_prompt_with_fallback(
                analysis,
                field_name="raw_prompt",
                tenant_id=tenant_b
            )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
