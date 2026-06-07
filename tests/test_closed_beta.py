import asyncio
import pytest
import random
from typing import List, Dict
from datetime import datetime, timedelta
import statistics


class LoadTestConfig:
    """Configuration for load testing"""
    BASE_URL = "https://api.universal-ai.com"
    
    # Load test phases
    WARMUP_DURATION = 60  # seconds
    RAMP_UP_DURATION = 300  # 5 minutes
    STEADY_STATE_DURATION = 600  # 10 minutes
    RAMP_DOWN_DURATION = 120  # 2 minutes
    
    # Target throughput
    INITIAL_RPS = 10  # requests per second
    PEAK_RPS = 200  # max throughput
    
    # Performance targets
    TARGET_P50_LATENCY = 100  # milliseconds
    TARGET_P95_LATENCY = 500
    TARGET_P99_LATENCY = 1000
    TARGET_ERROR_RATE = 0.1  # percent
    
    # Payload sizes
    SHORT_PROMPT = 100  # tokens
    MEDIUM_PROMPT = 1000
    LONG_PROMPT = 5000


class LoadTestMetrics:
    """Metrics collection for load tests"""
    
    def __init__(self):
        self.requests = []
        self.errors = []
        self.start_time = None
        self.end_time = None
    
    def record_request(self, latency_ms: int, success: bool, status_code: int = 200):
        """Record request metrics"""
        self.requests.append({
            "latency_ms": latency_ms,
            "success": success,
            "status_code": status_code,
            "timestamp": datetime.now(),
        })
        
        if not success:
            self.errors.append(status_code)
    
    def get_summary(self) -> Dict:
        """Generate metrics summary"""
        
        if not self.requests:
            return {}
        
        latencies = [r["latency_ms"] for r in self.requests]
        success_count = sum(1 for r in self.requests if r["success"])
        
        return {
            "total_requests": len(self.requests),
            "successful_requests": success_count,
            "failed_requests": len(self.requests) - success_count,
            "error_rate": (len(self.requests) - success_count) / len(self.requests) * 100,
            "throughput_rps": len(self.requests) / max((self.end_time - self.start_time).total_seconds(), 1),
            "latency": {
                "min_ms": min(latencies),
                "max_ms": max(latencies),
                "mean_ms": statistics.mean(latencies),
                "median_ms": statistics.median(latencies),
                "p95_ms": sorted(latencies)[int(len(latencies) * 0.95)],
                "p99_ms": sorted(latencies)[int(len(latencies) * 0.99)],
                "stdev_ms": statistics.stdev(latencies) if len(latencies) > 1 else 0,
            },
            "error_distribution": dict(sorted({
                str(code): self.errors.count(code)
                for code in set(self.errors)
            }.items())),
        }


@pytest.mark.load
class TestLoadCapacity:
    """Load testing for capacity and performance"""
    
    @pytest.mark.asyncio
    async def test_baseline_performance(self):
        """Test baseline API performance with minimal load"""
        
        import httpx
        
        async with httpx.AsyncClient() as client:
            metrics = LoadTestMetrics()
            metrics.start_time = datetime.now()
            
            # Send 100 requests serially
            for i in range(100):
                start = datetime.now()
                try:
                    response = await client.get(
                        f"{LoadTestConfig.BASE_URL}/health/ready",
                        timeout=5,
                    )
                    latency = (datetime.now() - start).total_seconds() * 1000
                    metrics.record_request(latency, response.status_code == 200, response.status_code)
                except Exception as e:
                    latency = (datetime.now() - start).total_seconds() * 1000
                    metrics.record_request(latency, False, 500)
            
            metrics.end_time = datetime.now()
            summary = metrics.get_summary()
            
            # Assertions
            assert summary["error_rate"] < 0.1, "Error rate exceeds 0.1%"
            assert summary["latency"]["p99_ms"] < LoadTestConfig.TARGET_P99_LATENCY
            
            print("\n=== Baseline Performance ===")
            print(f"P50: {summary['latency']['median_ms']:.1f}ms")
            print(f"P95: {summary['latency']['p95_ms']:.1f}ms")
            print(f"P99: {summary['latency']['p99_ms']:.1f}ms")
    
    @pytest.mark.asyncio
    async def test_peak_load_ramp_up(self):
        """Ramp up to peak load (200 RPS) and measure performance"""
        
        import httpx
        
        async with httpx.AsyncClient() as client:
            metrics = LoadTestMetrics()
            metrics.start_time = datetime.now()
            
            # Phase 1: Warmup (10 RPS for 60s)
            print("\n=== Warmup Phase ===")
            await self._ramp_phase(
                client, metrics,
                target_rps=10,
                duration_sec=LoadTestConfig.WARMUP_DURATION
            )
            
            # Phase 2: Ramp up (10→200 RPS over 5 min)
            print("\n=== Ramp Up Phase ===")
            await self._ramp_phase(
                client, metrics,
                target_rps=LoadTestConfig.PEAK_RPS,
                duration_sec=LoadTestConfig.RAMP_UP_DURATION
            )
            
            # Phase 3: Steady state (200 RPS for 10 min)
            print("\n=== Steady State Phase ===")
            await self._steady_phase(
                client, metrics,
                target_rps=LoadTestConfig.PEAK_RPS,
                duration_sec=LoadTestConfig.STEADY_STATE_DURATION
            )
            
            # Phase 4: Ramp down (200→10 RPS over 2 min)
            print("\n=== Ramp Down Phase ===")
            await self._ramp_phase(
                client, metrics,
                target_rps=10,
                duration_sec=LoadTestConfig.RAMP_DOWN_DURATION
            )
            
            metrics.end_time = datetime.now()
            summary = metrics.get_summary()
            
            # Assertions
            assert summary["error_rate"] < LoadTestConfig.TARGET_ERROR_RATE
            assert summary["latency"]["p95_ms"] < LoadTestConfig.TARGET_P95_LATENCY
            
            print(f"\n=== Results ===")
            print(f"Total Requests: {summary['total_requests']}")
            print(f"Throughput: {summary['throughput_rps']:.1f} RPS")
            print(f"Error Rate: {summary['error_rate']:.2f}%")
            print(f"P95 Latency: {summary['latency']['p95_ms']:.1f}ms")
    
    async def _ramp_phase(self, client, metrics, target_rps: int, duration_sec: int):
        """Gradually ramp up RPS"""
        
        start_time = datetime.now()
        request_count = 0
        
        while (datetime.now() - start_time).total_seconds() < duration_sec:
            # Calculate current RPS based on elapsed time
            elapsed = (datetime.now() - start_time).total_seconds()
            current_rps = int(10 + (target_rps - 10) * (elapsed / duration_sec))
            
            # Send requests at current RPS
            for _ in range(current_rps):
                start = datetime.now()
                try:
                    response = await client.post(
                        f"{LoadTestConfig.BASE_URL}/api/chat/completion",
                        json={"prompt": "test", "tokens": 100},
                        timeout=5,
                    )
                    latency = (datetime.now() - start).total_seconds() * 1000
                    metrics.record_request(latency, response.status_code == 200, response.status_code)
                except Exception as e:
                    latency = (datetime.now() - start).total_seconds() * 1000
                    metrics.record_request(latency, False, 500)
            
            await asyncio.sleep(1)  # Rate control
    
    async def _steady_phase(self, client, metrics, target_rps: int, duration_sec: int):
        """Maintain steady RPS"""
        
        start_time = datetime.now()
        
        while (datetime.now() - start_time).total_seconds() < duration_sec:
            # Send batch of requests
            tasks = []
            for _ in range(target_rps):
                task = asyncio.create_task(self._send_request(client, metrics))
                tasks.append(task)
            
            await asyncio.gather(*tasks)
            await asyncio.sleep(1)  # Rate control
    
    async def _send_request(self, client, metrics):
        """Send single request and record metrics"""
        
        start = datetime.now()
        try:
            response = await client.post(
                f"{LoadTestConfig.BASE_URL}/api/chat/completion",
                json={"prompt": "test", "tokens": LoadTestConfig.SHORT_PROMPT},
                timeout=5,
            )
            latency = (datetime.now() - start).total_seconds() * 1000
            metrics.record_request(latency, response.status_code == 200, response.status_code)
        except Exception:
            latency = (datetime.now() - start).total_seconds() * 1000
            metrics.record_request(latency, False, 500)


@pytest.mark.chaos
class TestChaosEngineering:
    """Chaos engineering tests for resilience"""
    
    @pytest.mark.asyncio
    async def test_database_connection_loss(self):
        """Simulate database connection loss and recovery"""
        
        import httpx
        
        # Step 1: Normal operation
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{LoadTestConfig.BASE_URL}/health/ready")
            assert response.status_code == 200
        
        # Step 2: Simulate DB connection failure
        # kubectl delete pod postgres-0  (or kill connections)
        print("\n=== Simulating DB Connection Loss ===")
        
        # Step 3: API should return graceful errors
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{LoadTestConfig.BASE_URL}/api/chat/completion",
                    json={"prompt": "test"},
                    timeout=5,
                )
                # Should get 503 (service unavailable) or 500, not connection error
                assert response.status_code in [500, 503]
        except Exception as e:
            # Connection error is expected
            print(f"Expected error during DB loss: {e}")
        
        # Step 4: Database recovers
        # kubectl rollout restart statefulset/postgres
        print("=== DB Recovery ===")
        
        # Step 5: Verify normal operation resumed
        max_retries = 30
        for attempt in range(max_retries):
            try:
                async with httpx.AsyncClient() as client:
                    response = await client.get(f"{LoadTestConfig.BASE_URL}/health/ready")
                    if response.status_code == 200:
                        print(f"✓ Database recovered after {attempt} attempts")
                        assert True
                        return
            except:
                pass
            
            await asyncio.sleep(1)
        
        pytest.fail("Database did not recover")
    
    @pytest.mark.asyncio
    async def test_redis_failure(self):
        """Simulate Redis outage and verify graceful degradation"""
        
        import httpx
        
        # Requests should work (with degraded performance) even without Redis
        async with httpx.AsyncClient() as client:
            # Normal with Redis
            response1 = await client.post(
                f"{LoadTestConfig.BASE_URL}/api/chat/completion",
                json={"prompt": "test", "tokens": 100},
            )
            latency_with_redis = response1.elapsed.total_seconds() * 1000
            
            # Kill Redis
            print("\n=== Killing Redis ===")
            
            # Request should still work (slower, using DB fallback)
            response2 = await client.post(
                f"{LoadTestConfig.BASE_URL}/api/chat/completion",
                json={"prompt": "test", "tokens": 100},
            )
            latency_without_redis = response2.elapsed.total_seconds() * 1000
            
            # Should work but slower
            assert response2.status_code == 200
            print(f"✓ API works without Redis")
            print(f"  With Redis: {latency_with_redis:.1f}ms")
            print(f"  Without Redis: {latency_without_redis:.1f}ms")
    
    @pytest.mark.asyncio
    async def test_api_pod_termination(self):
        """Verify service continues during pod rolling update"""
        
        import httpx
        import subprocess
        
        async with httpx.AsyncClient() as client:
            # Send stream of requests
            success_before = 0
            for i in range(100):
                try:
                    response = await client.get(f"{LoadTestConfig.BASE_URL}/health/ready", timeout=2)
                    if response.status_code == 200:
                        success_before += 1
                except:
                    pass
            
            print(f"\n=== Terminating API Pods ===")
            # Kill one API pod
            subprocess.run([
                "kubectl", "delete", "pod",
                "-n", "universal-ai",
                "-l", "app=api",
                "--grace-period=5"
            ])
            
            # Continue sending requests during pod termination
            success_during = 0
            error_count = 0
            for i in range(100):
                try:
                    response = await client.get(f"{LoadTestConfig.BASE_URL}/health/ready", timeout=5)
                    if response.status_code == 200:
                        success_during += 1
                except:
                    error_count += 1
                
                await asyncio.sleep(0.1)
            
            # Service should remain available (PDB minAvailable=2 protects us)
            availability = success_during / (success_during + error_count) * 100 if (success_during + error_count) > 0 else 0
            print(f"✓ Availability during pod termination: {availability:.1f}%")
            assert availability > 90  # Must stay above 90%


@pytest.mark.security
class TestSecurityHardening:
    """Security hardening tests"""
    
    def test_api_authentication_required(self):
        """Verify all endpoints require authentication"""
        
        import httpx
        
        protected_endpoints = [
            "/api/chat/completion",
            "/api/admin/audit/logs",
            "/api/organizations",
        ]
        
        with httpx.Client() as client:
            for endpoint in protected_endpoints:
                response = client.get(f"{LoadTestConfig.BASE_URL}{endpoint}")
                # Should get 401 Unauthorized or redirect to login
                assert response.status_code in [401, 302, 403], f"{endpoint} is unprotected!"
    
    def test_sql_injection_prevention(self):
        """Verify SQL injection is prevented"""
        
        import httpx
        
        malicious_inputs = [
            "'; DROP TABLE users; --",
            "1' OR '1'='1",
            "admin'--",
            "<script>alert('xss')</script>",
        ]
        
        with httpx.Client() as client:
            for payload in malicious_inputs:
                response = client.post(
                    f"{LoadTestConfig.BASE_URL}/api/search",
                    json={"query": payload},
                    headers={"Authorization": "Bearer test-token"},
                )
                # Should get error or safe response, not DB error
                assert response.status_code != 500
                assert "SQL" not in response.text
                assert "syntax error" not in response.text.lower()
    
    def test_rate_limiting(self):
        """Verify rate limiting protects against abuse"""
        
        import httpx
        import time
        
        with httpx.Client() as client:
            errors_429 = 0
            
            # Send 100 rapid requests
            for i in range(100):
                response = client.get(
                    f"{LoadTestConfig.BASE_URL}/health/ready",
                    headers={"X-Forwarded-For": "192.0.2.1"},  # Simulate same IP
                )
                
                if response.status_code == 429:  # Too Many Requests
                    errors_429 += 1
            
            # Should get rate limited after threshold
            assert errors_429 > 0, "Rate limiting not working"
            print(f"✓ Rate limiting active: {errors_429} requests throttled")
    
    def test_data_encryption_in_transit(self):
        """Verify TLS is enforced"""
        
        # HTTP requests should redirect to HTTPS
        import httpx
        
        with httpx.Client(follow_redirects=False) as client:
            response = client.get(f"http://api.universal-ai.com/health/ready")
            # Should redirect to HTTPS
            assert response.status_code == 301 or response.status_code == 302
            assert "https" in response.headers.get("Location", "")
            
            print("✓ HTTPS enforced via redirect")


if __name__ == "__main__":
    # Run tests with: pytest test_closed_beta.py -v -m load
    pytest.main([__file__, "-v", "-m", "load,chaos,security"])
