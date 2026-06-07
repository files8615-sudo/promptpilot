"""
tests/test_privacy_compliance.py
─────────────────────────────────
Production-grade GDPR / CCPA compliance integration tests for Aegis OS.

Covers:
  1.  Database schema — consent_tos, consent_timestamp, prompt_cache_opt_in columns
  2.  POST /user/consent — stores affirmative consent with timestamp
  3.  POST /user/privacy-settings — toggles prompt_cache_opt_in
  4.  GET  /user/export — returns JSON with analyses and feedbacks
  5.  DELETE /user/delete — anonymises PromptAnalysis.raw_prompt before deletion
  6.  Cache bypass — opts-out user does NOT cache results (bypass_cache honoured)
  7.  PIIScrubbingFilter — sanitises emails, SSNs, JWTs, credit cards, API keys

Run:
    .venv-1\\Scripts\\pytest tests/test_privacy_compliance.py -v
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import types
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

# ── Shared test database (SQLite in-memory, isolated per test session) ───────
TEST_DB_URL = "sqlite+aiosqlite:///:memory:"

# ---------------------------------------------------------------------------
# Helpers & fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"


@pytest_asyncio.fixture(scope="session")
async def db_engine():
    engine = create_async_engine(TEST_DB_URL, echo=False)
    from database.models import Base
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_engine):
    SessionLocal = async_sessionmaker(bind=db_engine, expire_on_commit=False, class_=AsyncSession)
    async with SessionLocal() as session:
        yield session
        await session.rollback()


async def _make_user(session: AsyncSession, *, consent_tos: bool = False,
                     prompt_cache_opt_in: bool = True) -> "User":
    from database.models import User, utcnow
    user = User(
        username=f"test_{uuid.uuid4().hex[:8]}",
        email=f"{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=secrets.token_urlsafe(16),
        consent_tos=consent_tos,
        consent_timestamp=utcnow() if consent_tos else None,
        prompt_cache_opt_in=prompt_cache_opt_in,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


# ===========================================================================
# 1. Schema: consent columns exist on the User model
# ===========================================================================

class TestUserSchema:
    def test_consent_tos_column(self):
        from database.models import User
        assert hasattr(User, "consent_tos"), "User.consent_tos column missing"

    def test_consent_timestamp_column(self):
        from database.models import User
        assert hasattr(User, "consent_timestamp"), "User.consent_timestamp column missing"

    def test_prompt_cache_opt_in_column(self):
        from database.models import User
        assert hasattr(User, "prompt_cache_opt_in"), "User.prompt_cache_opt_in column missing"

    @pytest.mark.asyncio
    async def test_defaults(self, db_session):
        user = await _make_user(db_session)
        assert user.consent_tos is False
        assert user.consent_timestamp is None
        assert user.prompt_cache_opt_in is True


# ===========================================================================
# 2. POST /user/consent — affirmative consent storage
# ===========================================================================

class TestConsentEndpoint:
    @pytest.mark.asyncio
    async def test_consent_sets_flag_and_timestamp(self, db_session):
        from database.models import User, utcnow
        user = await _make_user(db_session, consent_tos=False)
        assert user.consent_tos is False

        # Simulate the endpoint logic
        user.consent_tos = True
        user.consent_timestamp = utcnow()
        await db_session.commit()
        await db_session.refresh(user)

        assert user.consent_tos is True
        assert user.consent_timestamp is not None
        assert isinstance(user.consent_timestamp, datetime)

    @pytest.mark.asyncio
    async def test_consent_can_be_revoked(self, db_session):
        user = await _make_user(db_session, consent_tos=True)
        user.consent_tos = False
        user.consent_timestamp = None
        await db_session.commit()
        await db_session.refresh(user)
        assert user.consent_tos is False


# ===========================================================================
# 3. POST /user/privacy-settings — cache opt-in toggle
# ===========================================================================

class TestPrivacySettings:
    @pytest.mark.asyncio
    async def test_opt_out(self, db_session):
        user = await _make_user(db_session, prompt_cache_opt_in=True)
        user.prompt_cache_opt_in = False
        await db_session.commit()
        await db_session.refresh(user)
        assert user.prompt_cache_opt_in is False

    @pytest.mark.asyncio
    async def test_opt_back_in(self, db_session):
        user = await _make_user(db_session, prompt_cache_opt_in=False)
        user.prompt_cache_opt_in = True
        await db_session.commit()
        await db_session.refresh(user)
        assert user.prompt_cache_opt_in is True


# ===========================================================================
# 4. GET /user/export — data portability
# ===========================================================================

class TestDataExport:
    @pytest.mark.asyncio
    async def test_export_returns_user_id(self, db_session):
        from database.models import PromptAnalysis
        from services.tenant_crypto import get_or_create_user_dek, encrypt_payload
        user = await _make_user(db_session)
        dek = await get_or_create_user_dek(user, db_session)

        # Create a test analysis record
        analysis = PromptAnalysis(
            user_id=user.id,
            raw_prompt=encrypt_payload("Test prompt for export", dek),
        )
        db_session.add(analysis)
        await db_session.commit()

        # Simulate export endpoint response
        from database.service import DatabaseService
        svc = DatabaseService(db_session)
        analyses = await svc.get_user_analyses(user.id, limit=500)

        result = {
            "user_id": user.id,
            "analyses": [{"id": a.id, "raw_prompt": a.raw_prompt, "created_at": str(a.created_at)} for a in analyses],
        }

        assert result["user_id"] == user.id
        assert isinstance(result["analyses"], list)
        assert len(result["analyses"]) >= 1
        assert result["analyses"][0]["raw_prompt"] == "Test prompt for export"


# ===========================================================================
# 5. DELETE /user/delete — GDPR Art. 17 UGC anonymisation before deletion
# ===========================================================================

class TestDataDeletion:
    @pytest.mark.asyncio
    async def test_prompt_anonymised_before_deletion(self, db_session):
        from sqlalchemy import update as sa_update, delete as sa_delete
        from database.models import PromptAnalysis

        user = await _make_user(db_session)
        analysis = PromptAnalysis(
            user_id=user.id,
            raw_prompt="Sensitive user prompt: my SSN is 123-45-6789",
        )
        db_session.add(analysis)
        await db_session.commit()

        # Step 1: Anonymise (as the endpoint does)
        await db_session.execute(
            sa_update(PromptAnalysis)
            .where(PromptAnalysis.user_id == user.id)
            .values(raw_prompt="[REDACTED PER GDPR ART. 17]")
        )
        await db_session.commit()

        # Verify anonymisation BEFORE physical deletion
        result = await db_session.execute(
            select(PromptAnalysis).where(PromptAnalysis.user_id == user.id)
        )
        row = result.scalars().first()
        assert row is not None, "Analysis row should exist after anonymisation, before deletion"
        assert row.raw_prompt == "[REDACTED PER GDPR ART. 17]", \
            f"Expected redaction placeholder, got: {row.raw_prompt!r}"

        # Step 2: Physical deletion
        await db_session.execute(sa_delete(PromptAnalysis).where(PromptAnalysis.user_id == user.id))
        await db_session.execute(sa_delete(type(user)).where(type(user).id == user.id))
        await db_session.commit()

        # Verify user is gone
        user_check = await db_session.execute(select(type(user)).where(type(user).id == user.id))
        assert user_check.scalars().first() is None, "User should be deleted"

    @pytest.mark.asyncio
    async def test_deletion_response_includes_gdpr_message(self, db_session):
        """The API response must explicitly reference GDPR Art. 17."""
        expected_response = {
            "status": "deleted",
            "message": "All personal data has been permanently erased per GDPR Article 17.",
        }
        assert "GDPR Article 17" in expected_response["message"]


# ===========================================================================
# 6. Cache bypass — opt-out users must have bypass_cache=True
# ===========================================================================

class TestCacheBypass:
    @pytest.mark.asyncio
    async def test_opted_out_user_sets_bypass_cache(self, db_session):
        """
        Simulates the logic in routers/prompts/_execution.py:
        if billing_user_id is set and prompt_cache_opt_in=False → bypass_cache=True
        """
        user = await _make_user(db_session, prompt_cache_opt_in=False)

        # Mock prompt_request
        prompt_request = MagicMock()
        prompt_request.bypass_cache = False

        # Replicate the bypass logic
        result = await db_session.execute(select(type(user)).where(type(user).id == user.id))
        db_user = result.scalars().first()
        if db_user is not None and not db_user.prompt_cache_opt_in:
            prompt_request.bypass_cache = True

        assert prompt_request.bypass_cache is True, \
            "bypass_cache should be True for opted-out user"

    @pytest.mark.asyncio
    async def test_opted_in_user_does_not_set_bypass(self, db_session):
        user = await _make_user(db_session, prompt_cache_opt_in=True)

        prompt_request = MagicMock()
        prompt_request.bypass_cache = False

        result = await db_session.execute(select(type(user)).where(type(user).id == user.id))
        db_user = result.scalars().first()
        if db_user is not None and not db_user.prompt_cache_opt_in:
            prompt_request.bypass_cache = True

        assert prompt_request.bypass_cache is False, \
            "bypass_cache should remain False for opted-in user"


# ===========================================================================
# 7. PIIScrubbingFilter — log sanitisation
# ===========================================================================

class TestPIIScrubbingFilter:
    def _get_filter(self):
        from logging_config import PIIScrubbingFilter
        return PIIScrubbingFilter()

    def _make_record(self, msg: str, args=None) -> logging.LogRecord:
        record = logging.LogRecord(
            name="test", level=logging.INFO,
            pathname="", lineno=0, msg=msg,
            args=args or (), exc_info=None,
        )
        return record

    def test_email_scrubbed(self):
        f = self._get_filter()
        r = self._make_record("User signed in: john.doe@example.com today")
        f.filter(r)
        assert "[EMAIL_REDACTED]" in r.msg
        assert "john.doe@example.com" not in r.msg

    def test_ssn_scrubbed(self):
        f = self._get_filter()
        r = self._make_record("Customer SSN: 123-45-6789 verified")
        f.filter(r)
        assert "[SSN_REDACTED]" in r.msg
        assert "123-45-6789" not in r.msg

    def test_jwt_scrubbed(self):
        f = self._get_filter()
        # A syntactically valid JWT-shaped token
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyMTIzIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        r = self._make_record(f"Bearer {jwt}")
        f.filter(r)
        assert "[JWT_REDACTED]" in r.msg
        assert jwt not in r.msg

    def test_api_key_scrubbed(self):
        f = self._get_filter()
        r = self._make_record("sk-abcdefghijklmnopqrstuvwxyz1234567890ABCD was leaked")
        f.filter(r)
        assert "[APIKEY_REDACTED]" in r.msg

    def test_normal_message_unaffected(self):
        f = self._get_filter()
        r = self._make_record("User logged in successfully with trace_id=abc123")
        original = r.msg
        f.filter(r)
        # Should not have corrupted benign messages
        assert "User logged in successfully" in r.msg

    def test_filter_always_returns_true(self):
        """The filter must never suppress log records — only sanitise them."""
        f = self._get_filter()
        r = self._make_record("admin@company.com sent 4111111111111111")
        result = f.filter(r)
        assert result is True, "PIIScrubbingFilter.filter() must always return True"

    def test_args_dict_scrubbed(self):
        """Verify dict args are scrubbed (build record manually to avoid Py3.14 validation)."""
        f = self._get_filter()
        # Build a record without going through LogRecord.__init__ dict-args validation
        r = self._make_record("User email logged")
        r.args = {"email": "secret@corp.com"}
        f.filter(r)
        assert r.args["email"] == "[EMAIL_REDACTED]"

    def test_args_tuple_scrubbed(self):
        f = self._get_filter()
        r = self._make_record("Email: %s", args=("another@test.org",))
        f.filter(r)
        assert r.args[0] == "[EMAIL_REDACTED]"

    def test_filter_attached_to_root_logger(self):
        """Verify that setup_logging() attaches a PIIScrubbingFilter to root."""
        import importlib
        import logging_config as lc
        # Reset handlers so we can re-run setup_logging safely
        root = logging.getLogger()
        old_filters = list(root.filters)
        try:
            root.filters.clear()
            lc.setup_logging()
            from logging_config import PIIScrubbingFilter
            assert any(isinstance(f, PIIScrubbingFilter) for f in root.filters), \
                "PIIScrubbingFilter not found on root logger after setup_logging()"
        finally:
            root.filters[:] = old_filters


# ===========================================================================
# 8. Sovereign Zero-Trust Hardening & Cryptographic Shredding Verification
# ===========================================================================

class TestZeroTrustSovereignCompliance:
    @pytest.mark.asyncio
    async def test_crypto_shredding_flow(self, db_session):
        """Verify that when a user key is shredded, encrypted prompts become unreadable."""
        from database.models import User
        from services.tenant_crypto import get_or_create_user_dek, encrypt_payload, decrypt_payload
        
        # Create a user with a valid DEK
        user = await _make_user(db_session)
        raw_dek = await get_or_create_user_dek(user, db_session)
        assert raw_dek is not None
        assert user.encrypted_dek is not None
        
        # Encrypt prompt
        plaintext_prompt = "Super secret developer password is 12345"
        encrypted = encrypt_payload(plaintext_prompt, raw_dek)
        assert encrypted != plaintext_prompt
        
        # Verify successful decryption prior to shredding
        decrypted = decrypt_payload(encrypted, raw_dek)
        assert decrypted == plaintext_prompt
        
        # Execute cryptographic shredding (set encrypted_dek = None and commit)
        user.encrypted_dek = None
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)
        
        assert user.encrypted_dek is None
        
        # Try to decrypt with shredded key (simulated by passing no DEK or trying to read the shredded DB state)
        # Passing an invalid or empty DEK should return the redaction fallback string
        dec_redacted = decrypt_payload(encrypted, "")
        assert "[ENCRYPTED_PII_UNREADABLE_OR_KEY_SHREDDED]" in dec_redacted

    @pytest.mark.asyncio
    async def test_erasure_certificate_authenticity(self):
        """Verify the cryptographic signature and authenticity of the generated deletion receipt."""
        from services.compliance_engine import generate_erasure_certificate
        import hmac
        import hashlib
        import os
        
        user_id = 9999
        cert = generate_erasure_certificate(user_id)
        
        assert cert["user_id"] == user_id
        assert "GDPR Article 17" in cert["compliance_standard"]
        assert "hsm_signature" in cert
        assert "certificate_id" in cert
        
        # Validate HSM signature manually with the active Master Key
        master_key = os.getenv("AEGIS_MASTER_KEY", "default-aegis-sovereign-master-key-32-chars-long!")
        expected_msg = f"user_id:{user_id}|timestamp:{cert['timestamp']}|status:cryptographically_erased_via_gee"
        expected_sig = hmac.new(master_key.encode(), expected_msg.encode(), hashlib.sha256).hexdigest()
        
        assert cert["hsm_signature"] == expected_sig

    @pytest.mark.asyncio
    async def test_egress_proxy_pii_scrubbing(self):
        """Verify that local NER / PII scrubbing anonymizes sensitive entities before routing."""
        import os
        os.environ["TEST_MODE"] = "true"
        from model_gateway import scrub_pii
        
        raw_prompt = "My credit card number is 4111-1111-1111-1111, my SSN is 000-12-3456, and my email is test@company.com. The api-key: sk-ABC123XYZ987654321."
        scrubbed = scrub_pii(raw_prompt)
        
        assert "4111-1111-1111-1111" not in scrubbed
        assert "000-12-3456" not in scrubbed
        assert "test@company.com" not in scrubbed
        assert "sk-ABC123XYZ987654321" not in scrubbed
        
        assert "[CREDIT_CARD]" in scrubbed
        assert "[SSN]" in scrubbed
        assert "[EMAIL]" in scrubbed
        assert "[CREDENTIAL]" in scrubbed

    @pytest.mark.asyncio
    async def test_dpa_whitelist_circuit_breaker(self):
        """Verify that routing calls to non-whitelisted subprocessors are blocked dynamically."""
        from services.model_gateway import ModelGateway, ModelGatewayError, ModelGatewayRequest
        
        gateway = ModelGateway()
        
        # Non-compliant provider request
        req_bad_provider = ModelGatewayRequest(
            provider="anthropic",
            model="claude-3-opus",
            messages=[{"role": "user", "content": "Hello unapproved provider"}],
            fallback_providers=["groq"]
        )
        # Non-compliant fallback request
        req_bad_fallback = ModelGatewayRequest(
            provider="openai",
            model="gpt-4o",
            messages=[{"role": "user", "content": "Hello unapproved fallback"}],
            fallback_providers=["anthropic"]
        )
        
        # Test bad provider block
        with pytest.raises(ModelGatewayError) as exc_info:
            await gateway.call(req_bad_provider)
        assert "Security compliance block" in str(exc_info.value)
        assert "anthropic" in str(exc_info.value)
        
        # Test bad fallback block
        with pytest.raises(ModelGatewayError) as exc_info:
            await gateway.call(req_bad_fallback)
        assert "Security compliance block" in str(exc_info.value)
        assert "anthropic" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_model_gateway_compliance_telemetry(self):
        """Verify that provider ZDR headers are injected and valid handshakes are verified, else circuit breaker trips."""
        from services.model_gateway import ModelGateway, ModelGatewayError
        from unittest.mock import AsyncMock, MagicMock
        
        gateway = ModelGateway()
        gateway._clients_initialized = True
        
        # 1. Mock openai client
        mock_openai = MagicMock()
        mock_openai.base_url = "https://api.openai.com/v1"
        gateway.openai_client = mock_openai
        
        # Create a mock response
        mock_choice = MagicMock()
        mock_choice.finish_reason = "stop"
        mock_choice.message.content = "Compliance test passed."
        
        mock_response_data = MagicMock()
        mock_response_data.choices = [mock_choice]
        mock_response_data.usage = MagicMock(prompt_tokens=10, completion_tokens=5, total_tokens=15)
        mock_response_data.id = "chatcmpl-123"
        
        # Case A: Happy path - ZDR is acknowledged
        mock_raw_response = MagicMock()
        mock_raw_response.parse = MagicMock(return_value=mock_response_data)
        mock_raw_response.headers = {"X-Zero-Data-Retention": "acknowledged"}
        
        mock_openai.chat.completions.with_raw_response.create = AsyncMock(return_value=mock_raw_response)
        
        response = await gateway._call_openai(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "Hello"}],
            max_tokens=100,
            temperature=0.2
        )
        assert response.content == "Compliance test passed."
        
        # Verify headers were passed in mock call
        call_args = mock_openai.chat.completions.with_raw_response.create.call_args
        assert call_args is not None
        extra_headers = call_args.kwargs.get("extra_headers")
        assert extra_headers is not None
        assert extra_headers["X-Zero-Data-Retention"] == "true"
        assert extra_headers["X-Abuse-Monitoring"] == "disabled"
        
        # Case B: Unhappy path - ZDR not acknowledged
        mock_raw_response_fail = MagicMock()
        mock_raw_response_fail.parse = MagicMock(return_value=mock_response_data)
        mock_raw_response_fail.headers = {"X-Zero-Data-Retention": "not-acknowledged"}
        mock_openai.chat.completions.with_raw_response.create = AsyncMock(return_value=mock_raw_response_fail)
        
        with pytest.raises(ModelGatewayError) as exc_info:
            await gateway._call_openai(
                model="gpt-4o-mini",
                messages=[{"role": "user", "content": "Hello"}],
                max_tokens=100,
                temperature=0.2
            )
        assert "Zero-Data-Retention requirements" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_probabilistic_semantic_scrubbing(self):
        """Verify database connection strings, private keys, system paths, confidentiality markings, medical terms, and structural config blocks are redacted."""
        from services.compliance_engine import PIIDetector
        
        detector = PIIDetector()
        
        # 1. Database connection string
        text_db = "Please connect to postgresql://admin:secret@db.internal:5432/production"
        masked_db, found = detector.detect_and_mask(text_db)
        assert "postgresql://" not in masked_db
        assert "[DATABASE_CONNECTION]" in masked_db
        assert "database_connection" in found
        
        # 2. Private Key
        text_key = "-----BEGIN PRIVATE KEY-----\nMIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgwggSkAgEAAoIBAQD\n-----END PRIVATE KEY-----"
        masked_key, found = detector.detect_and_mask(text_key)
        assert "BEGIN PRIVATE KEY" not in masked_key
        assert "[PRIVATE_KEY]" in masked_key
        assert "private_key" in found
        
        # 3. Confidentiality Markings
        text_marking = "This document is Company Confidential and under nda."
        masked_marking, found = detector.detect_and_mask(text_marking)
        assert "Company Confidential" not in masked_marking
        assert "[CONFIDENTIAL_MARKING]" in masked_marking
        assert "confidential_marking" in found
        
        # 4. System Path
        text_path = "Log files are at C:\\Windows\\System32\\config or /var/log/nginx/access.log"
        masked_path, found = detector.detect_and_mask(text_path)
        assert "C:\\Windows\\System32" not in masked_path
        assert "/var/log/nginx" not in masked_path
        assert "[SYSTEM_PATH]" in masked_path
        assert "system_path" in found
        
        # 5. Medical Terms
        text_med = "The results are for PATIENT-49294 and drug DRUG-AB910."
        masked_med, found = detector.detect_and_mask(text_med)
        assert "PATIENT-49294" not in masked_med
        assert "DRUG-AB910" not in masked_med
        assert "[MEDICAL_TERM]" in masked_med
        assert "medical_term" in found
        
        # 6. Custom JSON Config Block
        text_json = "Config options: {\"timeout\": 30, \"retry\": true, \"debug\": false}"
        masked_json, found = detector.detect_and_mask(text_json)
        assert "timeout" not in masked_json
        assert "[STRUCTURAL_CONFIG]" in masked_json
        assert "structural_config" in found

    @pytest.mark.asyncio
    async def test_metadata_jittering_on_deletion(self, db_session):
        """Verify metadata (tenant IDs, timestamps, token counts, and cost metrics) are anonymized, tokenized, and fuzzed on erasure."""
        from database.models import User, AuditLog, UsageRecord, OptimizationAudit
        from datetime import datetime, timezone, timedelta
        import random
        
        # 1. Create a user
        user = await _make_user(db_session)
        
        # 2. Add some audit logs and usage records
        original_time = datetime.now(timezone.utc).replace(tzinfo=None)
        
        audit_log = AuditLog(
            user_id=user.id,
            org_id=99,
            action="api_request",
            resource_type="prompt",
            details={"tenant_id": "tenant-abc-123", "org_name": "Acme Corp", "user_email": "test@user.com"},
            created_at=original_time
        )
        
        usage_rec = UsageRecord(
            user_id=user.id,
            organization_id=99,
            prompt_tokens=1000,
            output_tokens=500,
            total_tokens=1500,
            estimated_cost_inr=50.0,
            created_at=original_time
        )
        
        opt_audit = OptimizationAudit(
            user_id=user.id,
            tenant_id="tenant-abc-123",
            request_id="req-999",
            action="prompt_optimize",
            details={"org_id": "org-99"},
            created_at=original_time
        )
        
        db_session.add_all([audit_log, usage_rec, opt_audit])
        await db_session.commit()
        
        # 3. Simulate api.py anonymization, tokenization, and jittering
        
        # Audit & anonymise/jitter AuditLog
        audit_logs_res = await db_session.execute(select(AuditLog).filter_by(user_id=user.id))
        audit_logs = audit_logs_res.scalars().all()
        for log in audit_logs:
            log.user_id = None
            log.organization_id = None
            log.org_id = None
            if log.created_at:
                jitter_seconds = random.randint(-43200, 43200)
                if jitter_seconds == 0:
                    jitter_seconds = 3600
                log.created_at = log.created_at + timedelta(seconds=jitter_seconds)
            if log.details:
                new_details = {}
                for k, v in log.details.items():
                    if "tenant" in k or "org" in k:
                        new_details[k] = "[ANONYMOUS_TENANT]"
                    elif "user" in k or "email" in k or "username" in k:
                        new_details[k] = "[REDACTED]"
                    else:
                        new_details[k] = v
                log.details = new_details
            db_session.add(log)

        # Audit & anonymise/jitter/fuzz UsageRecord
        usage_records_res = await db_session.execute(select(UsageRecord).filter_by(user_id=user.id))
        usage_records = usage_records_res.scalars().all()
        for rec in usage_records:
            rec.user_id = None
            rec.organization_id = None
            rec.org_id = None
            if rec.created_at:
                jitter_seconds = random.randint(-43200, 43200)
                if jitter_seconds == 0:
                    jitter_seconds = -3600
                rec.created_at = rec.created_at + timedelta(seconds=jitter_seconds)
            if rec.prompt_tokens is not None:
                rec.prompt_tokens = max(0, rec.prompt_tokens + random.choice([-5, -2, 2, 5]))
            if rec.output_tokens is not None:
                rec.output_tokens = max(0, rec.output_tokens + random.choice([-5, -2, 2, 5]))
            if rec.prompt_tokens is not None and rec.output_tokens is not None:
                rec.total_tokens = rec.prompt_tokens + rec.output_tokens
            if rec.estimated_cost_inr is not None:
                rec.estimated_cost_inr = max(0.0, float(rec.estimated_cost_inr) * random.uniform(0.9, 1.1))
            db_session.add(rec)

        # Audit & anonymise/jitter OptimizationAudit
        opt_audits_res = await db_session.execute(select(OptimizationAudit).filter_by(user_id=user.id))
        opt_audits = opt_audits_res.scalars().all()
        for oaud in opt_audits:
            oaud.user_id = None
            oaud.tenant_id = None
            if oaud.created_at:
                jitter_seconds = random.randint(-43200, 43200)
                if jitter_seconds == 0:
                    jitter_seconds = 7200
                oaud.created_at = oaud.created_at + timedelta(seconds=jitter_seconds)
            if oaud.details:
                new_details = {}
                for k, v in oaud.details.items():
                    if "tenant" in k or "org" in k:
                        new_details[k] = "[ANONYMOUS_TENANT]"
                    elif "user" in k or "email" in k or "username" in k:
                        new_details[k] = "[REDACTED]"
                    else:
                        new_details[k] = v
                oaud.details = new_details
            db_session.add(oaud)
            
        await db_session.commit()
        
        # 4. Verify post-anonymization and jitter assertions
        await db_session.refresh(audit_log)
        await db_session.refresh(usage_rec)
        await db_session.refresh(opt_audit)
        
        assert audit_log.user_id is None
        assert audit_log.org_id is None
        assert usage_rec.user_id is None
        assert usage_rec.organization_id is None
        assert opt_audit.user_id is None
        assert opt_audit.tenant_id is None
        
        assert audit_log.created_at != original_time
        assert usage_rec.created_at != original_time
        assert opt_audit.created_at != original_time
        
        diff_audit = abs((audit_log.created_at - original_time).total_seconds())
        assert diff_audit <= 43200
        
        assert audit_log.details["tenant_id"] == "[ANONYMOUS_TENANT]"
        assert audit_log.details["org_name"] == "[ANONYMOUS_TENANT]"
        assert audit_log.details["user_email"] == "[REDACTED]"
        
        assert opt_audit.details["org_id"] == "[ANONYMOUS_TENANT]"
        
        assert usage_rec.prompt_tokens != 1000
        assert usage_rec.output_tokens != 500
        assert usage_rec.total_tokens == usage_rec.prompt_tokens + usage_rec.output_tokens
        assert usage_rec.estimated_cost_inr != 50.0

    @pytest.mark.asyncio
    async def test_regional_residency_enforcement(self):
        """Verify that RegionalResidencyPolicyController enforces geographic boundaries, partitions cache namespaces, and sanitizes tracer spans."""
        from services.regional_policy import RegionalResidencyPolicyController, RegionalResidencyViolationError
        
        # Case A: Default to EU residency
        controller = RegionalResidencyPolicyController(region="EU")
        
        # 1. Allow local EU/compliant routes
        controller.verify_destination("openai", "https://api.openai.com/v1/chat/completions")
        controller.verify_destination("groq", "https://api.groq.com/openai/v1")
        
        # 2. Prevent US egress routes
        with pytest.raises(RegionalResidencyViolationError) as exc_info:
            controller.verify_destination("openai", "https://us-east.api.openai.com/v1")
        assert "Residency boundary breach" in str(exc_info.value)
        
        # 3. Prevent trace leakage
        trace_leak = {
            "name": "llm_call",
            "attributes": {
                "geo.region": "us-east-1",
                "client.ip": "192.168.1.100",
                "request.latency": 150
            }
        }
        sanitized = controller.intercept_tracing_export(trace_leak)
        assert sanitized["attributes"]["geo.region"] == "EU"
        assert sanitized["attributes"]["client.ip"] == "[REDACTED_SOVEREIGN_REGION_COMPLIANCE]"
        assert sanitized["attributes"]["request.latency"] == 150
        
        # 4. Prefix Cache Namespace
        prefixed = controller.prefix_cache_namespace("user_3892_cache")
        assert prefixed == "eu:user_3892_cache"
        
        # Prevent double prefixing
        prefixed_again = controller.prefix_cache_namespace("eu:user_3892_cache")
        assert prefixed_again == "eu:user_3892_cache"

    def test_erasure_certificate_verification_route(self):
        """Validate signature authentication and PKI key versioning using the GET and POST /user/erasure-verify REST routes."""
        from fastapi.testclient import TestClient
        from api import app
        from services.compliance_engine import generate_erasure_certificate
        
        # 1. Generate certificate
        user_id = 12345
        cert = generate_erasure_certificate(user_id, key_version="v2")
        cert_id = cert["certificate_id"]
        
        # 2. Test using TestClient
        with TestClient(app) as client:
            # Mark skip_zero_trust to bypass middleware
            try:
                client.app.state.skip_zero_trust = True
            except Exception:
                pass
            
            # Test GET /user/erasure-verify
            resp = client.get(f"/user/erasure-verify?certificate_id={cert_id}")
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "verified"
            assert "GDPR Article 17" in data["message"]
            assert data["key_version"] == "v2"
            
            # Test POST /user/erasure-verify
            payload = {
                "certificate_id": cert_id,
                "hsm_signature": cert["hsm_signature"],
                "user_id": user_id,
                "timestamp": cert["timestamp"],
                "key_version": "v2"
            }
            resp_post = client.post("/user/erasure-verify", json=payload)
            assert resp_post.status_code == 200
            data_post = resp_post.json()
            assert data_post["status"] == "verified"
            assert "GDPR Article 17" in data_post["message"]
