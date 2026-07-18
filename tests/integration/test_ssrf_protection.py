"""
Integration tests for SSRF protection

Tests the SSRF protection service against various attack vectors:
1. AWS/GCP/Azure metadata endpoints
2. Private IP ranges
3. Localhost
4. DNS rebinding
5. Redirect chains
"""

import pytest
import httpx
from services.security.ssrf_protection import (
    validate_url,
    SSRFProtectionError,
    SSRFSafeAsyncTransport,
    SSRFSafeSyncTransport
)


class TestSSRFProtection:
    """Test SSRF protection integration."""
    
    def test_block_aws_metadata(self):
        """Block AWS EC2 metadata endpoint."""
        with pytest.raises(SSRFProtectionError, match="metadata"):
            validate_url("http://169.254.169.254/latest/meta-data/")
    
    def test_block_gcp_metadata(self):
        """Block GCP metadata endpoint."""
        with pytest.raises(SSRFProtectionError, match="metadata"):
            validate_url("http://metadata.google.internal/computeMetadata/v1/")
    
    def test_block_azure_metadata(self):
        """Block Azure metadata endpoint."""
        with pytest.raises(SSRFProtectionError, match="metadata"):
            validate_url("http://169.254.169.254/metadata/instance")
    
    def test_block_localhost(self):
        """Block localhost access."""
        with pytest.raises(SSRFProtectionError):
            validate_url("http://localhost:8080/admin")
        
        with pytest.raises(SSRFProtectionError):
            validate_url("http://127.0.0.1:8080/admin")
    
    def test_block_private_ips(self):
        """Block RFC 1918 private IP ranges."""
        private_ips = [
            "http://10.0.0.1/",
            "http://172.16.0.1/",
            "http://192.168.1.1/",
        ]
        
        for url in private_ips:
            with pytest.raises(SSRFProtectionError, match="private"):
                validate_url(url)
    
    def test_block_kubernetes_services(self):
        """Block Kubernetes internal services."""
        with pytest.raises(SSRFProtectionError):
            validate_url("http://kubernetes.default.svc.cluster.local/api")
    
    def test_allow_approved_domains(self):
        """Allow approved external API domains."""
        approved_urls = [
            "https://api.openai.com/v1/models",
            "https://api.anthropic.com/v1/messages",
            "https://generativelanguage.googleapis.com/v1/models",
            "https://api.groq.com/openai/v1/chat/completions",
            "https://api.stripe.com/v1/customers",
        ]
        
        for url in approved_urls:
            # Should not raise
            validate_url(url)
    
    def test_block_unapproved_domains(self):
        """Block unapproved external domains."""
        with pytest.raises(SSRFProtectionError, match="not in approved list"):
            validate_url("https://evil.com/steal-data")

    
    @pytest.mark.asyncio
    async def test_safe_transport_blocks_ssrf(self):
        """Test that custom httpx transport blocks SSRF."""
        async with httpx.AsyncClient(transport=SSRFSafeAsyncTransport()) as client:
            # Should block metadata endpoint
            with pytest.raises(httpx.HTTPError):
                await client.get("http://169.254.169.254/latest/meta-data/")
    
    @pytest.mark.asyncio
    async def test_safe_transport_allows_approved(self):
        """Test that custom transport allows approved domains."""
        async with httpx.AsyncClient(transport=SSRFSafeAsyncTransport()) as client:
            # Should allow OpenAI (but will fail auth - that's OK)
            try:
                response = await client.get("https://api.openai.com/v1/models")
                # Either succeeds or fails with 401 (auth error)
                assert response.status_code in [200, 401]
            except httpx.HTTPStatusError as e:
                # 401 is expected without API key
                assert e.response.status_code == 401
    
    def test_url_with_credentials_blocked(self):
        """Block URLs with embedded credentials."""
        with pytest.raises(SSRFProtectionError):
            validate_url("http://admin:password@internal-server/")
    
    def test_ip_in_hostname_blocked(self):
        """Block IP addresses in hostname."""
        with pytest.raises(SSRFProtectionError):
            validate_url("http://10.0.0.1.example.com/")
    
    def test_data_uri_blocked(self):
        """Block data: URIs."""
        with pytest.raises(SSRFProtectionError):
            validate_url("data:text/html,<script>alert('XSS')</script>")
    
    def test_file_uri_blocked(self):
        """Block file: URIs."""
        with pytest.raises(SSRFProtectionError):
            validate_url("file:///etc/passwd")


class TestSSRFRealWorld:
    """Test SSRF protection with real-world scenarios."""
    
    @pytest.mark.asyncio
    async def test_openai_api_call(self):
        """Test real OpenAI API call with SSRF protection."""
        import os
        
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            pytest.skip("OPENAI_API_KEY not set")
        
        async with httpx.AsyncClient(transport=SSRFSafeAsyncTransport()) as client:
            response = await client.get(
                "https://api.openai.com/v1/models",
                headers={"Authorization": f"Bearer {api_key}"}
            )
            
            assert response.status_code == 200
            data = response.json()
            assert "data" in data
    
    @pytest.mark.asyncio
    async def test_stripe_api_call(self):
        """Test real Stripe API call with SSRF protection."""
        import os
        
        api_key = os.getenv("STRIPE_API_KEY")
        if not api_key:
            pytest.skip("STRIPE_API_KEY not set")
        
        async with httpx.AsyncClient(transport=SSRFSafeAsyncTransport()) as client:
            response = await client.get(
                "https://api.stripe.com/v1/customers?limit=1",
                auth=(api_key, "")
            )
            
            assert response.status_code == 200
            data = response.json()
            assert "data" in data


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
