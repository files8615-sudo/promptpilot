import asyncio
import random
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from services.model_gateway import ModelGateway, ModelGatewayRequest, ModelAttempt
from services.trust_assurance import (
    reconcile_tee_consensus,
    verify_operator_consensus,
    validate_operator_session,
)
from services.regional_policy import (
    RegionalResidencyPolicyController,
    audit_isa_diversification,
    verify_silicon_escrow,
)
from services.opentelemetry_setup import SovereignSpanProcessor
import shared_state


@pytest.mark.asyncio
async def test_multi_tee_consensus_probabilistic_sampling():
    """
    Test Multi-TEE Consensus probabilistic sampling:
    - 5% baseline.
    - 100% for PII or high-risk requests.
    """
    gateway = ModelGateway()
    
    # Mock _call_internal
    mock_call_internal = AsyncMock()
    gateway._call_internal = mock_call_internal

    # Case 1: Baseline request (non-PII, non-high-risk), random.random() > 0.05 (no TEE consensus)
    req_normal = ModelGatewayRequest(
        messages=[{"role": "user", "content": "Hello world"}],
        model="gpt-4o-mini",
        provider="openai",
    )
    with patch("random.random", return_value=0.10):
        await gateway.call(req_normal)
        mock_call_internal.assert_called_once_with(req_normal, tee_enclave=None)
        mock_call_internal.reset_mock()

    # Case 2: Baseline request, random.random() <= 0.05 (triggers TEE consensus)
    with patch("random.random", return_value=0.03):
        # We need mock_call_internal to return a mock response for TEE reconciliation
        mock_resp = MagicMock()
        mock_resp.content = "AMD Response"
        mock_call_internal.return_value = mock_resp

        # Mock reconcile_tee_consensus
        with patch("services.trust_assurance.reconcile_tee_consensus", new_callable=AsyncMock) as mock_recon:
            await gateway.call(req_normal)
            # Should call with tee_enclave="amd-sev-snp"
            mock_call_internal.assert_any_call(req_normal, tee_enclave="amd-sev-snp")
            mock_call_internal.reset_mock()

    # Case 3: PII request (triggers TEE consensus 100% of the time)
    req_pii = ModelGatewayRequest(
        messages=[{"role": "user", "content": "My SSN is 123-45-6789"}],
        model="gpt-4o-mini",
        provider="openai",
    )
    with patch("random.random", return_value=0.99):
        mock_resp = MagicMock()
        mock_resp.content = "PII response"
        mock_call_internal.return_value = mock_resp

        with patch("services.trust_assurance.reconcile_tee_consensus", new_callable=AsyncMock) as mock_recon:
            await gateway.call(req_pii)
            mock_call_internal.assert_any_call(req_pii, tee_enclave="amd-sev-snp")
            mock_call_internal.reset_mock()

    # Case 4: High-Risk request (header-triggered verification 100% of the time)
    req_high_risk = ModelGatewayRequest(
        messages=[{"role": "user", "content": "Execute admin action"}],
        model="gpt-4o-mini",
        provider="openai",
        metadata={"X-High-Risk": "true"},
    )
    with patch("random.random", return_value=0.99):
        mock_resp = MagicMock()
        mock_resp.content = "High risk response"
        mock_call_internal.return_value = mock_resp

        with patch("services.trust_assurance.reconcile_tee_consensus", new_callable=AsyncMock) as mock_recon:
            await gateway.call(req_high_risk)
            mock_call_internal.assert_any_call(req_high_risk, tee_enclave="amd-sev-snp")
            mock_call_internal.reset_mock()


@pytest.mark.asyncio
async def test_asynchronous_secondary_verification():
    """
    Test that primary (AMD SEV-SNP) is run synchronously and secondary (Intel TDX) is run asynchronously in the background.
    """
    gateway = ModelGateway()
    
    # Mock _call_internal to track executions
    executions = []
    async def mock_call_impl(req, tee_enclave=None):
        executions.append(tee_enclave)
        mock_resp = MagicMock()
        mock_resp.content = f"Response from {tee_enclave}"
        return mock_resp

    gateway._call_internal = mock_call_impl

    req = ModelGatewayRequest(
        messages=[{"role": "user", "content": "Test"}],
        model="gpt-4o-mini",
        provider="openai",
    )

    with patch("random.random", return_value=0.01):
        with patch("services.trust_assurance.reconcile_tee_consensus", new_callable=AsyncMock) as mock_recon:
            # We trigger the call
            resp = await gateway.call(req)
            
            # The returned response should be the primary synchronous one
            assert resp.content == "Response from amd-sev-snp"
            assert "amd-sev-snp" in executions
            
            # Wait briefly to allow background task (Intel TDX) to run
            await asyncio.sleep(0.05)
            
            assert "intel-tdx" in executions
            mock_recon.assert_called_once_with("Response from amd-sev-snp", "Response from intel-tdx")


@pytest.mark.asyncio
async def test_post_facto_reconciliation_scorecard():
    """
    Test TEE Post-Facto Reconciliation Cosine Similarity Scorecard:
    - Score >= 0.95: success
    - Score < 0.95: quarantines node and revokes keys
    """
    # Mock EmbeddingService
    mock_emb_service = MagicMock()
    mock_emb_service.get_embedding = AsyncMock(side_effect=lambda x: [1.0 if x == "AMD" else 0.95 if x == "TDX" else 0.0])
    mock_emb_service.cosine_similarity = MagicMock()

    # Case 1: Similarity >= 0.95 (Succeeds)
    mock_emb_service.cosine_similarity.return_value = 0.96
    with patch("services.trust_assurance.shared_state.redis_client", new_callable=AsyncMock) as mock_redis:
        with patch("services.embedding_service.EmbeddingService", return_value=mock_emb_service):
            res = await reconcile_tee_consensus("AMD Response", "TDX Response")
            assert res["status"] == "success"
            assert res["quarantined"] is False
            assert res["keys_revoked"] is False
            mock_redis.set.assert_not_called()

    # Case 2: Similarity < 0.95 (Quarantines and revokes keys)
    mock_emb_service.cosine_similarity.return_value = 0.90
    with patch("services.trust_assurance.shared_state.redis_client", new_callable=AsyncMock) as mock_redis:
        with patch("services.embedding_service.EmbeddingService", return_value=mock_emb_service):
            res = await reconcile_tee_consensus("AMD Response", "TDX Response")
            assert res["status"] == "diverged"
            assert res["quarantined"] is True
            assert res["keys_revoked"] is True
            mock_redis.set.assert_any_call("node:quarantined", "true")
            mock_redis.set.assert_any_call("node:keys_revoked", "true")


@pytest.mark.asyncio
async def test_chaff_cover_traffic_and_header_stripping():
    """
    Test Chaff/Cover Traffic generation:
    - Dynamic volume tracking & 4-hour moving average.
    - Trigger cover traffic when average volume < 2.0 requests/hour.
    - Egress stripping of X-Aegis-Chaff from OpenAI, Groq, and Claude.
    """
    gateway = ModelGateway()
    
    # 1. Dynamic volume tracking & 4-hour moving average
    gateway._record_request()
    gateway._record_request()
    # 2 requests in moving window => 2 / 4.0 = 0.5 requests/hour avg
    avg = gateway.get_4hr_moving_avg()
    assert avg == 0.5

    # 2. Trigger cover traffic
    # Mock call and breaker check
    gateway.call = AsyncMock()
    with patch.object(gateway, "check_provider_rate_limits", return_value=True):
        await gateway.trigger_chaff_if_needed("openai", "gpt-4o-mini")
        
        # Verify cover traffic was triggered with decoy prompt and chaff headers
        gateway.call.assert_called_once()
        chaff_req = gateway.call.call_args[0][0]
        assert isinstance(chaff_req, ModelGatewayRequest)
        assert chaff_req.metadata["X-Aegis-Chaff"] == "true"

    # 3. Egress stripping of X-Aegis-Chaff
    gateway = ModelGateway()
    gateway.openai_client = MagicMock()
    gateway.openai_client.base_url = "https://api.openai.com"
    gateway.openai_client.chat.completions = MagicMock()
    
    # Mock raw response
    mock_raw_resp = MagicMock()
    mock_raw_resp.parse.return_value = MagicMock(choices=[MagicMock(finish_reason="stop", message=MagicMock(content="OpenAI text"))], id="id")
    mock_raw_resp.headers = {"X-Zero-Data-Retention": "acknowledged"}
    gateway.openai_client.chat.completions.with_raw_response.create = AsyncMock(return_value=mock_raw_resp)

    # Make call
    with patch("services.regional_policy.RegionalResidencyPolicyController.verify_destination"):
        await gateway._call_openai(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "Test"}],
            max_tokens=100,
            temperature=0.2
        )
        
        # Verify OpenAI called without X-Aegis-Chaff in extra_headers
        call_args = gateway.openai_client.chat.completions.with_raw_response.create.call_args
        extra_headers = call_args[1]["extra_headers"]
        assert "X-Aegis-Chaff" not in extra_headers
        assert "x-aegis-chaff" not in extra_headers
        assert extra_headers["X-Zero-Data-Retention"] == "true"


def test_chaff_trace_filtering():
    """
    Test Chaff Trace Filtering:
    - SovereignSpanProcessor on_end drops/filters and redacts spans tagged with X-Aegis-Chaff: true
    """
    # Create mock OTel span and wrapped processor
    mock_span = MagicMock()
    mock_span.attributes = {"X-Aegis-Chaff": "true", "prompt": "decoy text"}
    
    # Store keys/values to check set_attribute calls
    set_attributes = {}
    def mock_set_attr(k, v):
        set_attributes[k] = v
    mock_span.set_attribute = mock_set_attr

    wrapped_proc = MagicMock()
    
    processor = SovereignSpanProcessor(wrapped_proc)
    processor.on_end(mock_span)
    
    # Verify wrapped processor was NOT called (dropped trace exporting)
    wrapped_proc.on_end.assert_not_called()
    
    # Verify attributes were redacted
    assert set_attributes["X-Aegis-Chaff"] == "[REDACTED_CHAFF]"
    assert set_attributes["prompt"] == "[REDACTED_CHAFF]"


def test_hardware_residency_and_supply_chain():
    """
    Test Hardware Residency & Supply Chain:
    - audit_isa_diversification checking active nodes for diversified ISAs.
    - verify_silicon_escrow checking xray_verified and tamper_seal_intact.
    """
    # 1. ISA diversification audits
    nodes_diversified = [
        {"id": "node-1", "arch": "amd-sev-snp"},
        {"id": "node-2", "arch": "intel-tdx"},
        {"id": "node-3", "arch": "arm-aarch64"},
    ]
    res_div = audit_isa_diversification(nodes_diversified)
    assert res_div["diversified"] is True
    assert "amd" in res_div["architectures"]
    assert "intel" in res_div["architectures"]
    assert "arm" in res_div["architectures"]

    nodes_non_diversified = [
        {"id": "node-1", "arch": "intel-tdx"},
        {"id": "node-2", "arch": "intel-tdx"},
    ]
    res_non_div = audit_isa_diversification(nodes_non_diversified)
    assert res_non_div["diversified"] is False

    # 2. Silicon transport escrow verification
    escrow_valid = {"xray_verified": True, "tamper_seal_intact": True}
    assert verify_silicon_escrow(escrow_valid) is True

    escrow_invalid_seal = {"xray_verified": True, "tamper_seal_intact": False}
    assert verify_silicon_escrow(escrow_invalid_seal) is False

    escrow_invalid_xray = {"xray_verified": False, "tamper_seal_intact": True}
    assert verify_silicon_escrow(escrow_invalid_xray) is False


def test_operator_consensus_and_session_isolation():
    """
    Test Operator Consensus & Session Isolation:
    - verify_operator_consensus: required_m consensus checking
    - validate_operator_session: returns clipboard_isolated and write_once_ledger_active
    """
    # 1. Operator consensus
    action = {"action": "rotate_secrets"}
    sigs_valid = [
        {"operator_id": "op-1", "signature": "sig-1"},
        {"operator_id": "op-2", "signature": "sig-2"},
        {"operator_id": "op-3", "signature": "sig-3"},
    ]
    # Unique operators = 3 >= 3
    assert verify_operator_consensus(action, sigs_valid, required_m=3) is True

    sigs_duplicate = [
        {"operator_id": "op-1", "signature": "sig-1"},
        {"operator_id": "op-1", "signature": "sig-1-dup"},
        {"operator_id": "op-2", "signature": "sig-2"},
    ]
    # Unique operators = 2 < 3
    assert verify_operator_consensus(action, sigs_duplicate, required_m=3) is False

    # 2. Operator session validation
    session_res = validate_operator_session("admin-session-xyz")
    assert session_res["clipboard_isolated"] is True
    assert session_res["write_once_ledger_active"] is True
    assert session_res["valid"] is True
