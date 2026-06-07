# AI Infrastructure & Advanced Improvements
## Enterprise AI Platform - Hyperscale Ready Design

---

## SECTION 7: AI INFRASTRUCTURE MODERNIZATION

## 7.1 Token Lifecycle Optimization [CRITICAL]

### Current State Problems
- No token budget enforcement per tenant/request
- Context explosion not capped
- Retry amplification multiplies token spend
- Hedging enabled without cost bounds
- No per-model token accounting

### Enterprise Redesign: Token Lifecycle Management

```python
# services/token_lifecycle_manager.py (NEW)

@dataclass
class TokenBudget:
    """Per-request token budget with enforcement."""
    
    tenant_id: str
    max_input_tokens: int  # Hard cap on input
    max_output_tokens: int  # Hard cap on output
    max_total_tokens: int  # Hard cap on combined
    total_spent_this_month: int
    budget_remaining_this_month: int
    warnings_enabled: bool = True
    
    def has_capacity_for_request(self, input_tokens: int) -> bool:
        """Can we process a request with this many input tokens?"""
        
        # Check monthly budget
        if self.total_spent_this_month + input_tokens > TENANT_MONTHLY_QUOTA[self.tenant_id]:
            return False
        
        # Check request-level limit
        if input_tokens > self.max_input_tokens:
            return False
        
        return True
    
    def get_output_token_limit(self, input_tokens: int) -> int:
        """Maximum output tokens allowed for this input."""
        
        # Conservative: reserve budget for retries
        reserved_for_retries = input_tokens * 1.08  # 8% for retries
        reserved_for_hedge = input_tokens * 1.35  # 35% for hedging
        
        total_reserved = input_tokens + reserved_for_retries + reserved_for_hedge
        
        available_output = self.max_total_tokens - total_reserved
        
        return min(
            available_output,
            self.max_output_tokens,
            self.budget_remaining_this_month - input_tokens,
        )


class TokenLifecycleManager:
    """Manage token spend across request lifecycle."""
    
    async def reserve_tokens(self,
                             tenant_id: str,
                             request_tokens: int,
                             reserved_by: str = "request") -> TokenReservation:
        """
        Reserve tokens for a request.
        
        Returns: reservation_id and max_output_tokens allowed
        Raises: InsufficientTokenBudget if no capacity
        """
        
        budget = await self.get_tenant_budget(tenant_id)
        
        if not budget.has_capacity_for_request(request_tokens):
            metrics.record(
                "token.budget_exceeded",
                tags={"tenant": tenant_id, "reason": "capacity_exceeded"}
            )
            raise InsufficientTokenBudget(
                f"Tenant {tenant_id} has no capacity for {request_tokens} tokens"
            )
        
        max_output = budget.get_output_token_limit(request_tokens)
        
        reservation_id = str(uuid.uuid4())
        
        # Store reservation in Redis (with timeout)
        await redis_ratelimit.setex(
            f"token_reservation:{reservation_id}",
            ex=3600,  # 1 hour expiry
            value=json.dumps({
                "tenant_id": tenant_id,
                "reserved_input_tokens": request_tokens,
                "max_output_tokens": max_output,
                "reserved_at": time.time(),
                "reserved_by": reserved_by,
            })
        )
        
        return TokenReservation(
            reservation_id=reservation_id,
            reserved_input_tokens=request_tokens,
            max_output_tokens=max_output,
        )
    
    async def record_usage(self,
                          reservation_id: str,
                          actual_input_tokens: int,
                          actual_output_tokens: int,
                          model: str,
                          provider: str):
        """Record actual token usage at completion."""
        
        # Get reservation details
        reservation_data = await redis_ratelimit.get(f"token_reservation:{reservation_id}")
        
        if not reservation_data:
            logger.warning(f"Reservation {reservation_id} not found")
            return
        
        reservation = json.loads(reservation_data)
        tenant_id = reservation["tenant_id"]
        
        # Validate we didn't exceed budget
        if actual_output_tokens > reservation["max_output_tokens"]:
            logger.error(
                f"Output tokens exceeded budget: {actual_output_tokens} > {reservation['max_output_tokens']}"
            )
            # Truncate to budget (should not happen if controls are strict)
            actual_output_tokens = reservation["max_output_tokens"]
        
        # Calculate cost
        cost_cents = await self.calculate_cost(
            input_tokens=actual_input_tokens,
            output_tokens=actual_output_tokens,
            model=model,
            provider=provider,
        )
        
        # Record in accounting ledger
        await db.execute(
            TokenLedger.insert().values(
                tenant_id=tenant_id,
                reservation_id=reservation_id,
                request_date=datetime.now(),
                model=model,
                provider=provider,
                input_tokens=actual_input_tokens,
                output_tokens=actual_output_tokens,
                cost_cents=cost_cents,
            )
        )
        
        # Update tenant monthly spend
        await redis_ratelimit.incrby(
            f"tenant_spend_month:{tenant_id}:{datetime.now().year}-{datetime.now().month:02d}",
            actual_input_tokens + actual_output_tokens,
        )
        
        # Alert if approaching monthly budget
        monthly_spend = await redis_ratelimit.get(
            f"tenant_spend_month:{tenant_id}:{datetime.now().year}-{datetime.now().month:02d}"
        )
        
        monthly_quota = TENANT_MONTHLY_QUOTA[tenant_id]
        spend_pct = int(monthly_spend) / monthly_quota
        
        if spend_pct > 0.90:
            await notify_tenant_budget_warning(tenant_id, spend_pct)
        
        metrics.record(
            "token.consumed",
            value=actual_input_tokens + actual_output_tokens,
            tags={
                "tenant": tenant_id,
                "model": model,
                "provider": provider,
            }
        )
    
    async def calculate_cost(self,
                            input_tokens: int,
                            output_tokens: int,
                            model: str,
                            provider: str) -> float:
        """Calculate cost in cents."""
        
        # Provider pricing (from contract or public rates)
        pricing = {
            ("openai", "gpt-4-turbo"): {
                "input_per_1m": 1000,  # $10 per 1M input tokens
                "output_per_1m": 3000,  # $30 per 1M output tokens
            },
            ("anthropic", "claude-3-opus"): {
                "input_per_1m": 1500,
                "output_per_1m": 6000,
            },
            ("groq", "llama-3-70b"): {
                "input_per_1m": 140,  # Much cheaper
                "output_per_1m": 180,
            },
        }
        
        key = (provider, model)
        if key not in pricing:
            raise ValueError(f"Unknown model pricing: {key}")
        
        rates = pricing[key]
        
        input_cost = (input_tokens / 1_000_000) * rates["input_per_1m"]
        output_cost = (output_tokens / 1_000_000) * rates["output_per_1m"]
        
        total_cost_dollars = input_cost + output_cost
        total_cost_cents = int(total_cost_dollars * 100)
        
        return total_cost_cents


# Per-request token budgets based on plan

TENANT_TOKEN_BUDGETS = {
    "free": TokenBudget(
        tenant_id="free",
        max_input_tokens=5000,  # 5k tokens max per request
        max_output_tokens=2000,  # 2k output max
        max_total_tokens=50000,  # 50k total per month
    ),
    "standard": TokenBudget(
        tenant_id="standard",
        max_input_tokens=30000,  # 30k tokens
        max_output_tokens=10000,
        max_total_tokens=5_000_000,  # 5M tokens/month
    ),
    "enterprise": TokenBudget(
        tenant_id="enterprise",
        max_input_tokens=100000,  # 100k tokens (full monorepo)
        max_output_tokens=50000,
        max_total_tokens=None,  # Unlimited (negotiated contract)
    ),
}
```

### 7.2 Multi-Model Orchestration [HIGH]

### Current Problem
- Always use same model regardless of request complexity
- No routing by request characteristics
- Small requests use expensive GPT-4 unnecessarily

### Enterprise Redesign

```python
# services/model_orchestrator.py (NEW)

class ModelRouter:
    """Route requests to appropriate model based on complexity."""
    
    async def select_model(self, request: PromptAnalysisRequest) -> ModelSelection:
        """
        Select model based on:
        - Request complexity
        - Token efficiency targets
        - Cost constraints
        - User preference
        """
        
        # Analyze request complexity
        complexity = await self.analyze_complexity(request)
        
        # Define model candidates by capability tier
        models_by_tier = {
            "simple": [  # Simple refactoring, documentation
                ("groq", "llama-3-70b", 0.001),  # Cost in $/1K tokens
                ("openai", "gpt-3.5-turbo", 0.003),
            ],
            "standard": [  # Code analysis, optimization
                ("groq", "llama-3-70b", 0.001),
                ("anthropic", "claude-3-haiku", 0.0008),
                ("openai", "gpt-4-turbo", 0.01),
            ],
            "complex": [  # Architecture decisions, complex reasoning
                ("anthropic", "claude-3-opus", 0.015),
                ("openai", "gpt-4-turbo", 0.01),
            ],
            "reasoning": [  # Requires extended thinking
                ("openai", "o1", 0.015),
                ("anthropic", "claude-3-opus", 0.015),
            ],
        }
        
        tier = complexity.tier  # "simple", "standard", "complex", "reasoning"
        candidates = models_by_tier.get(tier, models_by_tier["standard"])
        
        # Score candidates
        best_model = None
        best_score = float('inf')
        
        for provider, model, cost_per_1k in candidates:
            
            # Check provider availability
            availability = await self.get_provider_availability(provider)
            if availability < 0.95:
                continue  # Skip unavailable providers
            
            # Get provider latency
            p95_latency = await self.get_provider_p95_latency(provider)
            
            # Score: minimize cost, minimize latency, maximize quality
            # Quality is implicit: models within same tier are comparable
            score = (cost_per_1k * 100) + (p95_latency * 0.01)
            
            if score < best_score:
                best_score = score
                best_model = (provider, model)
        
        if not best_model:
            # Fallback to most expensive but reliable
            best_model = ("anthropic", "claude-3-opus")
        
        return ModelSelection(
            provider=best_model[0],
            model=best_model[1],
            complexity_tier=tier,
            reason=f"Selected {best_model[1]} for {tier} request",
        )
    
    async def analyze_complexity(self, request: PromptAnalysisRequest) -> RequestComplexity:
        """Determine request complexity class."""
        
        # Simple heuristics
        prompt_words = len(request.prompt.split())
        context_tokens = request.context_tokens if request.context else 0
        
        if prompt_words < 50 and context_tokens < 2000:
            tier = "simple"
            reasoning_required = False
        elif prompt_words < 500 and context_tokens < 10000:
            tier = "standard"
            reasoning_required = False
        elif prompt_words < 5000 and context_tokens < 50000:
            tier = "complex"
            reasoning_required = True
        else:
            tier = "reasoning"
            reasoning_required = True
        
        return RequestComplexity(
            tier=tier,
            reasoning_required=reasoning_required,
            prompt_words=prompt_words,
            context_tokens=context_tokens,
        )
```

### 7.3 Inference Resilience & Fallback [CRITICAL]

### Current Problem
- No offline fallback
- Provider unavailability = complete failure
- No cached results for identical requests

### Enterprise Redesign

```python
# services/inference_resilience.py (NEW)

class InferenceResilienceEngine:
    """Fallback strategies when providers fail."""
    
    async def call_with_multi_tier_fallback(self,
                                            request: PromptAnalysisRequest) -> InferenceResult:
        """
        Attempt inference with progressive fallback:
        1. Primary provider (best quality)
        2. Alternate provider (if primary slow/error)
        3. Cached result (if available)
        4. Template-based fallback (offline mode)
        """
        
        primary_provider, primary_model = await model_router.select_model(request)
        
        # Tier 1: Try primary provider
        try:
            result = await asyncio.wait_for(
                self.call_provider(primary_provider, primary_model, request),
                timeout=15.0
            )
            
            # Cache result
            await semantic_cache.store(request.prompt, result)
            
            return result
        
        except (asyncio.TimeoutError, ProviderError) as e:
            logger.warning(f"Primary provider {primary_provider} failed: {e}")
            metrics.record("inference.primary_fail", tags={"provider": primary_provider})
        
        # Tier 2: Check semantic cache (similar requests)
        try:
            cached = await semantic_cache.get(request.prompt)
            if cached and cached.hit:
                logger.info("Returning cached result after primary failure")
                metrics.record("inference.fallback_cache_hit")
                return cached.result
        except Exception as e:
            logger.warning(f"Cache lookup failed: {e}")
        
        # Tier 3: Try alternate provider
        alternate_providers = await self.get_alternate_providers(primary_provider)
        
        for alt_provider, alt_model in alternate_providers:
            try:
                result = await asyncio.wait_for(
                    self.call_provider(alt_provider, alt_model, request),
                    timeout=20.0  # Longer timeout for fallback
                )
                
                logger.info(f"Alternate provider {alt_provider} succeeded after {primary_provider} failed")
                metrics.record(
                    "inference.fallback_provider_success",
                    tags={"provider": alt_provider}
                )
                
                return result
            
            except Exception as e:
                logger.warning(f"Alternate provider {alt_provider} also failed: {e}")
                continue
        
        # Tier 4: Template-based fallback (offline mode)
        try:
            result = await self.generate_template_response(request)
            
            logger.warning("Generating template response (all providers down)")
            metrics.record("inference.fallback_template")
            
            return InferenceResult(
                output_text=result,
                model="template-fallback",
                cost_cents=0,
                is_cached=False,
                is_fallback=True,
                fallback_reason="All providers unavailable",
            )
        
        except Exception as e:
            logger.error(f"Template fallback also failed: {e}")
            raise InferenceUnavailableError("All inference tiers exhausted")
    
    async def generate_template_response(self, request: PromptAnalysisRequest) -> str:
        """
        Generate response from templates when providers down.
        
        This is not good quality but better than 503 error.
        """
        
        prompt = request.prompt
        
        # Detect request type
        if "refactor" in prompt.lower():
            return self.template_refactor(prompt)
        elif "explain" in prompt.lower():
            return self.template_explain(prompt)
        elif "test" in prompt.lower():
            return self.template_test(prompt)
        else:
            return self.template_generic(prompt)
    
    def template_refactor(self, prompt: str) -> str:
        """Template response for refactoring requests."""
        return """
        I apologize, our AI providers are currently unavailable. Here's a manual refactoring guideline:
        
        1. **Extract Methods**: Break large functions into smaller, focused methods
        2. **Use Meaningful Names**: Rename variables and functions for clarity
        3. **Reduce Nesting**: Use early returns and extract nested logic
        4. **Remove Duplication**: Consolidate repeated code patterns
        5. **Add Type Hints**: Improve code clarity with type annotations
        
        For detailed analysis, please try again in a few minutes.
        """
```

---

## SECTION 8: ENTERPRISE SECURITY HARDENING

## 8.1 Zero-Trust Model Implementation [CRITICAL]

### Current State
- No explicit zero-trust architecture
- Backend trusts extension implicitly
- Service-to-service auth missing
- No request signing or verification

### Enterprise Redesign

```yaml
# infrastructure/zero-trust-architecture.yaml (NEW)

# Zero-trust principles:
# 1. Never trust, always verify
# 2. Assume breach (defense in depth)
# 3. Verify every request, every time
# 4. Encrypt everything in transit and at rest
# 5. Authenticate user AND device AND request

apiVersion: v1
kind: Namespace
metadata:
  name: zero-trust-core

---
# Mutual TLS (mTLS) for all service-to-service communication
apiVersion: security.istio.io/v1beta1
kind: PeerAuthentication
metadata:
  name: default
  namespace: zero-trust-core
spec:
  mtls:
    mode: STRICT  # Require mTLS for all connections

---
# Authorization Policy: explicit allow-list
apiVersion: security.istio.io/v1beta1
kind: AuthorizationPolicy
metadata:
  name: api-to-redis-queue
  namespace: zero-trust-core
spec:
  selector:
    matchLabels:
      app: api
  rules:
    - from:
        - source:
            principals: ["cluster.local/ns/zero-trust-core/sa/api-worker"]  # Specific service account
      to:
        - operation:
            methods: ["POST"]  # Only specific methods
            paths: ["/redis/*"]
      when:
        - key: request.auth.claims[scope]
          values: ["queue:write"]  # Must have token scope

---
# Network Policy: restrict ingress/egress
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: api-network-policy
  namespace: zero-trust-core
spec:
  podSelector:
    matchLabels:
      app: api
  
  policyTypes:
    - Ingress
    - Egress
  
  ingress:
    - from:
        - namespaceSelector:
            matchLabels:
              name: ingress-nginx  # Only from ingress controller
      ports:
        - protocol: TCP
          port: 8000
  
  egress:
    - to:
        - namespaceSelector:
            matchLabels:
              name: zero-trust-core
      ports:
        - protocol: TCP
          port: 6379  # Redis
    - to:
        - namespaceSelector:
            matchLabels:
              name: zero-trust-core
      ports:
        - protocol: TCP
          port: 5432  # PostgreSQL
    - to:
        - podSelector:
            matchLabels:
              app: otel-collector  # Only to observability
    - to:
        - namespaceSelector: {}  # Allow external (providers, etc)
      ports:
        - protocol: TCP
          port: 443

---
# Service Account with minimal permissions
apiVersion: v1
kind: ServiceAccount
metadata:
  name: api-worker
  namespace: zero-trust-core

---
# RBAC: limit what API pods can do
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: api-minimal
  namespace: zero-trust-core
rules:
  - apiGroups: [""]
    resources: ["secrets"]
    verbs: ["get"]  # Read-only, specific secrets only
    resourceNames: ["api-tls-cert", "redis-auth"]
  - apiGroups: [""]
    resources: ["configmaps"]
    verbs: ["get"]
    resourceNames: ["api-config"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: api-minimal-binding
  namespace: zero-trust-core
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: api-minimal
subjects:
  - kind: ServiceAccount
    name: api-worker
    namespace: zero-trust-core
```

### Python zero-trust implementation

```python
# services/zero_trust.py (NEW)

class ZeroTrustValidator:
    """Validate every request with defense-in-depth."""
    
    async def validate_request(self, request: Request) -> ValidationResult:
        """
        Multi-layer validation:
        1. TLS cert verification
        2. JWT signature and claims
        3. Request signature (HMAC-SHA256)
        4. Device posture check
        5. Rate limiting
        6. Anomaly detection
        """
        
        # Layer 1: Verify client TLS cert
        try:
            client_cert = request.headers.get("X-Client-Cert")
            verified_identity = await self.verify_client_cert(client_cert)
        except:
            logger.warning("Client cert verification failed")
            raise ValidationError("Invalid client certificate")
        
        # Layer 2: Verify JWT
        token = self.extract_bearer_token(request)
        
        try:
            claims = await self.verify_jwt_token(token)
        except:
            logger.warning("JWT verification failed")
            raise ValidationError("Invalid or expired token")
        
        # Layer 3: Verify request signature
        # Request is signed with: HMAC-SHA256(method + path + body, shared_secret)
        signature = request.headers.get("X-Request-Signature")
        
        try:
            await self.verify_request_signature(request, signature, claims["key_id"])
        except:
            logger.warning("Request signature verification failed")
            raise ValidationError("Invalid request signature")
        
        # Layer 4: Device posture check (if applicable)
        if claims.get("device_required"):
            device_health = request.headers.get("X-Device-Health")
            
            try:
                await self.verify_device_posture(
                    device_id=claims.get("device_id"),
                    health_token=device_health
                )
            except:
                logger.warning("Device posture check failed")
                raise ValidationError("Device does not meet security requirements")
        
        # Layer 5: Rate limiting (per user, per IP, per API key)
        await self.enforce_rate_limits(claims["user_id"], request.client.host)
        
        # Layer 6: Anomaly detection
        # Is this user connecting from unexpected location/time?
        anomaly_score = await self.compute_anomaly_score(
            user_id=claims["user_id"],
            ip=request.client.host,
            user_agent=request.headers.get("User-Agent"),
        )
        
        if anomaly_score > 0.8:  # High anomaly
            logger.warning(f"High anomaly score {anomaly_score} for user {claims['user_id']}")
            
            # Challenge with MFA
            mfa_required = await self.require_mfa_challenge(claims["user_id"])
            if not mfa_required:
                raise ValidationError("MFA required for unusual access pattern")
        
        return ValidationResult(
            valid=True,
            user_id=claims["user_id"],
            tenant_id=claims["tenant_id"],
            scopes=claims["scope"].split(),
            device_id=claims.get("device_id"),
            identity=verified_identity,
        )
    
    async def verify_request_signature(self,
                                       request: Request,
                                       signature: str,
                                       key_id: str) -> bool:
        """Verify HMAC-SHA256 signature."""
        
        # Retrieve signing key (rotated regularly)
        key = await self.get_signing_key(key_id)
        
        # Reconstruct signed message: method|path|body_hash
        body = await request.body()
        body_hash = hashlib.sha256(body).hexdigest()
        
        signed_message = f"{request.method}|{request.url.path}|{body_hash}"
        
        # Compute HMAC
        expected_sig = hmac.new(
            key.encode(),
            signed_message.encode(),
            hashlib.sha256
        ).hexdigest()
        
        # Constant-time comparison (prevent timing attack)
        return hmac.compare_digest(signature, expected_sig)
    
    async def compute_anomaly_score(self,
                                    user_id: str,
                                    ip: str,
                                    user_agent: str) -> float:
        """
        Detect unusual access patterns.
        Returns score 0-1 (higher = more anomalous).
        """
        
        # Get user's historical access patterns
        history = await db.query_user_history(user_id, days=30)
        
        # Features:
        # - Geography (is IP in country user normally connects from?)
        # - Time-of-day (is this outside user's normal hours?)
        # - Device (is user_agent in list of known devices?)
        # - Velocity (is user making requests faster than humanly possible?)
        
        anomaly_score = 0.0
        
        # Geo anomaly
        user_country = history.most_common_country
        ip_country = await geoip_client.lookup(ip)
        
        if ip_country != user_country:
            anomaly_score += 0.3
            logger.info(f"User {user_id} from new country {ip_country}")
        
        # Time-of-day anomaly
        current_hour = datetime.now().hour
        normal_hours = history.active_hours  # e.g., [9, 10, 11, ... 17] (9am-5pm)
        
        if current_hour not in normal_hours:
            anomaly_score += 0.2
        
        # Device anomaly
        known_devices = history.known_user_agents
        
        if user_agent not in known_devices:
            anomaly_score += 0.2
        
        # Velocity anomaly
        recent_requests = await redis_ratelimit.get(f"user_requests_1m:{user_id}")
        
        if recent_requests and int(recent_requests) > 100:  # >100 requests/min
            anomaly_score += 0.3  # Likely bot/attack
        
        return min(1.0, anomaly_score)
```

---

## SECTION 9: ENTERPRISE OPERATIONS & RUNBOOKS

## 9.1 Incident Response Automation [HIGH]

### Critical Incidents & Auto-Mitigation

```python
# services/incident_responder.py (NEW)

class AutomatedIncidentResponder:
    """Automatically mitigate common incidents."""
    
    async def on_provider_timeout_cascade(self):
        """
        Incident: Provider timeouts causing cascading failures.
        Symptoms: Provider p95 > 20s, retry rate spike, queue age grows.
        
        Auto-mitigation:
        1. Open provider circuit breaker
        2. Disable hedging for this provider
        3. Reduce max_output_tokens by 50%
        4. Scale workers for alternate providers
        """
        
        # Detect: check if provider timeout rate is high
        openai_error_rate = await prometheus.query(
            'increase(provider_errors_total{provider="openai"}[5m]) / '
            'increase(provider_calls_total{provider="openai"}[5m])'
        )
        
        openai_p95_latency = await prometheus.query(
            'histogram_quantile(0.95, provider_latency_seconds{provider="openai"})'
        )
        
        if openai_error_rate > 0.2 and openai_p95_latency > 20:  # Triggered!
            
            logger.warning("Incident: OpenAI timeout cascade detected")
            
            # Mitigation 1: Open circuit breaker
            model_gateway.circuit_breakers["openai"].force_open(ttl=300)  # 5 min
            
            # Mitigation 2: Disable hedging
            model_gateway.hedging_enabled["openai"] = False
            
            # Mitigation 3: Reduce output tokens
            model_gateway.max_output_tokens["openai"] = 2000  # Was 4000
            
            # Mitigation 4: Scale alternate providers
            await kubernetes.scale_deployment("api-worker-anthropic", replicas=15)
            
            # Mitigation 5: Notify ops
            await incident_channel.send("""
            INCIDENT: OpenAI timeout cascade
            - Error rate: {openai_error_rate*100:.1f}%
            - p95 latency: {openai_p95_latency:.1f}s
            - Action: Opened circuit breaker, disabled hedging, scaled Anthropic
            - Next: Monitor for 5 min, manual review if not improving
            """)
            
            # Scheduled check in 5 min
            await asyncio.sleep(300)
            
            # Re-evaluate: if improving, leave mitigations; else escalate
            new_error_rate = await prometheus.query(
                'increase(provider_errors_total{provider="openai"}[5m]) / '
                'increase(provider_calls_total{provider="openai"}[5m])'
            )
            
            if new_error_rate > 0.15:
                # Still bad: escalate
                await incident_channel.send("ESCALATION: OpenAI still experiencing issues, manual intervention required")
            else:
                # Improving: allow to recover naturally
                logger.info("Provider error rate improving, allowing recovery")
    
    async def on_redis_memory_pressure(self):
        """
        Incident: Redis memory usage high (>80%).
        Risk: LRU eviction will delete critical state.
        
        Auto-mitigation:
        1. Trigger immediate garbage collection in Redis
        2. Evict cache entries older than 1h
        3. Increase Redis instance size
        4. Alert ops to review
        """
        
        redis_memory_pct = await prometheus.query(
            'redis_memory_used_bytes / redis_memory_max_bytes'
        )
        
        if redis_memory_pct > 0.80:
            
            logger.warning(f"Redis memory pressure: {redis_memory_pct*100:.1f}%")
            
            # Mitigation 1: Clean old cache entries
            ttl_seconds = 3600  # 1 hour
            await redis_cache.eval("""
                local keys = redis.call('keys', 'cache:*')
                for i, key in ipairs(keys) do
                    local age = redis.call('ttl', key)
                    if age > {} then
                        redis.call('del', key)
                    end
                end
            """.format(ttl_seconds))
            
            # Mitigation 2: Increase Redis size (request resize in K8s)
            await kubernetes.patch(
                "StatefulSet",
                "redis-cache",
                {
                    "spec": {
                        "template": {
                            "spec": {
                                "containers": [{
                                    "name": "redis",
                                    "resources": {
                                        "limits": {
                                            "memory": "16Gi"  # Increase from 8Gi
                                        }
                                    }
                                }]
                            }
                        }
                    }
                }
            )
            
            # Mitigation 3: Alert ops
            await incident_channel.send("""
            Redis memory pressure
            - Usage: {redis_memory_pct*100:.1f}%
            - Action: Evicted old cache entries, requested Redis resize
            - Check: Review Redis eviction stats and consider separate cache Redis
            """)
    
    async def on_queue_age_slo_breach(self):
        """
        Incident: Queue age exceeds SLO (>30s p95).
        Symptoms: Customers see slow analysis, queue depth grows.
        
        Auto-mitigation:
        1. Scale workers up
        2. Shed low-priority traffic
        3. Enable batch combining for cache requests
        """
        
        queue_age_p95 = await prometheus.query(
            'histogram_quantile(0.95, queue_age_seconds)'
        )
        
        if queue_age_p95 > 30:
            
            logger.warning(f"Queue age SLO breach: p95 = {queue_age_p95}s")
            
            # Mitigation 1: Scale workers to 2x current
            current_workers = await kubernetes.get_replica_count("api-worker")
            await kubernetes.scale_deployment("api-worker", replicas=current_workers * 2)
            
            # Mitigation 2: Shed low-priority traffic (free tier)
            admission_gate.set_free_tier_rejection_rate(0.5)  # Reject 50% of free tier
            
            # Mitigation 3: Enable cache combining
            model_gateway.cache_combining_enabled = True  # Batch identical requests
            
            # Mitigation 4: Alert ops
            await incident_channel.send("""
            Queue age SLO breach
            - Queue age p95: {queue_age_p95}s (SLO: 30s)
            - Action: Scaled workers 2x, shed 50% free tier, enabled cache combining
            - Estimated resolution: 5 min
            """)
            
            # Monitor recovery
            for i in range(5):
                await asyncio.sleep(60)
                new_queue_age = await prometheus.query(
                    'histogram_quantile(0.95, queue_age_seconds)'
                )
                
                if new_queue_age < 20:
                    logger.info(f"Queue age returning to normal: {new_queue_age}s")
                    # Allow to cool down; don't immediately scale down
                    break
```

### Runbook Example: "API Responding Slowly"

```markdown
# Runbook: API Responding Slowly (p95 > 500ms)

## Detection
Alert triggers when `http_request_duration_seconds{quantile="0.95"} > 0.5`

## Immediate Actions (Responder)

1. **Check dashboard:**
   ```
   - API Latency dashboard
   - Error rates by endpoint
   - Database pool utilization
   - Redis command latency
   - Provider call latency
   - WebSocket client count
   ```

2. **Identify bottleneck:**
   
   - If **database** is bottleneck:
     ```
     SELECT avg(query_time_ms), query
     FROM pg_stat_statements
     ORDER BY mean_time DESC
     LIMIT 10;
     ```
     → Check for full table scans, missing indexes
   
   - If **Redis** is bottleneck:
     ```
     redis-cli --latency
     redis-cli --stat
     ```
     → Check memory pressure, slow commands
   
   - If **model gateway** is bottleneck:
     ```
     query: histogram_quantile(0.95, provider_call_latency_seconds{provider="openai"})
     ```
     → Provider may be slow, check circuit breaker status
   
   - If **WebSocket** is bottleneck:
     ```
     query: websocket_sender_queue_depth_avg
     query: websocket_messages_dropped_rate
     ```
     → Slow clients blocking sends

3. **Automatic mitigation:**
   - System automatically triggers:
     - Shed low-priority traffic
     - Open circuit breaker if provider slow
     - Scale API pods (if available capacity)
   - Check `/incidents` dashboard for actions taken

4. **Manual intervention if needed:**
   
   ```bash
   # Scale API pods
   kubectl scale deployment api --replicas=20
   
   # Check if pods are running
   kubectl get pods -l app=api
   
   # Restart a specific pod (if stuck)
   kubectl delete pod api-xxxxx
   
   # Check pod logs
   kubectl logs api-xxxxx --tail=100 --follow
   
   # Check for events
   kubectl describe pod api-xxxxx
   ```

5. **Escalation (if manual actions don't help):**
   - Page on-call infrastructure engineer
   - Suspected causes:
     - Database failover in progress
     - Kubernetes node issue
     - Network connectivity degradation
     - DDoS/attack

## Post-Incident

1. **Collect incident details:**
   ```
   - Duration: start_time -> end_time
   - Peak latency: ___ms
   - Affected users: ___% (traffic served)
   - Root cause: ___
   ```

2. **Create postmortem:**
   - What was the root cause?
   - Why weren't alerts faster?
   - What should we fix to prevent recurrence?

3. **Implement preventive improvements:**
   - Add more aggressive alerting threshold?
   - Increase autoscaling limits?
   - Optimize database queries?
   - Improve caching?
```

---

## SECTION 10: COST OPTIMIZATION

## 10.1 AI Spend Control & Optimization

```python
# services/cost_optimizer.py (NEW)

class CostOptimizer:
    """Minimize AI spend while meeting SLAs."""
    
    async def optimize_provider_routing(self):
        """
        Daily cost analysis: which provider gives best cost/quality?
        Adjust routing weights accordingly.
        """
        
        daily_cost_by_provider = await db.query("""
            SELECT provider, model, COUNT(*) as call_count,
                   SUM(cost_cents) as total_cost,
                   AVG(output_tokens) as avg_output_tokens,
                   AVG(EXTRACT(EPOCH FROM response_time)) as avg_latency_s,
                   SUM(CASE WHEN status='error' THEN 1 ELSE 0 END)::float / COUNT(*) as error_rate
            FROM model_calls
            WHERE created_at > NOW() - INTERVAL '1 day'
            GROUP BY provider, model
            ORDER BY total_cost DESC
        """)
        
        # Analysis: cost per call, cost per thousand tokens, quality metrics
        analysis = {}
        for row in daily_cost_by_provider:
            cost_per_call_cents = row.total_cost / row.call_count
            cost_per_1k_tokens = (row.total_cost / row.avg_output_tokens / row.call_count) * 1000
            
            analysis[f"{row.provider}:{row.model}"] = {
                "cost_per_call": cost_per_call_cents,
                "cost_per_1k_tokens": cost_per_1k_tokens,
                "error_rate": row.error_rate,
                "avg_latency_s": row.avg_latency_s,
                "call_count": row.call_count,
                "total_cost": row.total_cost,
            }
        
        # Recommendations
        cheapest = min(analysis, key=lambda x: analysis[x]["cost_per_call"])
        
        logger.info(f"Cost analysis: Cheapest model is {cheapest} at {analysis[cheapest]['cost_per_call']:.2f}¢/call")
        
        # Suggest routing changes
        if analysis[cheapest]["error_rate"] < 0.05:  # If error rate is low
            logger.info(f"Recommending migration to {cheapest} for cost savings")
            
            # Calculate projected monthly savings
            total_daily_calls = sum(row.call_count for row in daily_cost_by_provider)
            current_avg_cost = sum(row.total_cost for row in daily_cost_by_provider) / total_daily_calls
            cheaper_cost = analysis[cheapest]["cost_per_call"]
            
            monthly_savings = (current_avg_cost - cheaper_cost) * total_daily_calls * 30
            logger.info(f"Projected monthly savings: ${monthly_savings/100:.0f}")
    
    async def recommend_context_pruning_improvements(self):
        """
        Analyze: are we pruning effectively?
        If not, recommend stricter limits.
        """
        
        pruning_stats = await db.query("""
            SELECT AVG(input_tokens_before_prune) as avg_input,
                   AVG(input_tokens_after_prune) as avg_after,
                   AVG(output_tokens) as avg_output,
                   SUM(cost_cents) as daily_cost
            FROM model_calls
            WHERE created_at > NOW() - INTERVAL '1 day'
        """)
        
        pruning_ratio = (stats.avg_input - stats.avg_after) / stats.avg_input
        
        if pruning_ratio < 0.40:  # We're not pruning enough
            logger.warning(f"Low pruning ratio: {pruning_ratio*100:.0f}% (target: 40%+)")
            logger.warning(f"Daily cost: ${stats.daily_cost / 100:.0f}")
            logger.info("Recommendation: Lower file count limits in LocalSupervisor")
            logger.info("Recommendation: Increase relevance threshold in embeddings search")
    
    async def optimize_hedging_strategy(self):
        """
        Analyze: is hedging helping or hurting?
        Calculate ROI of speculative calls.
        """
        
        hedging_stats = await db.query("""
            SELECT COUNT(*) as hedge_attempts,
                   SUM(CASE WHEN hedged_response_faster THEN 1 ELSE 0 END) as win_count,
                   AVG(CASE WHEN hedged_response_faster THEN hedge_latency_reduction_ms END) as avg_gain_ms,
                   SUM(hedge_cost_cents) as total_hedge_cost
            FROM model_calls
            WHERE is_hedged = true
            AND created_at > NOW() - INTERVAL '1 day'
        """)
        
        win_rate = hedging_stats.win_count / hedging_stats.hedge_attempts
        roi = hedging_stats.avg_gain_ms * hedging_stats.win_count - hedging_stats.total_hedge_cost
        
        logger.info(f"Hedging ROI: Win rate {win_rate*100:.0f}%, Avg gain {hedging_stats.avg_gain_ms}ms")
        
        if win_rate < 0.20:  # Hedging backfiring
            logger.warning("Hedging win rate too low, disabling")
            model_gateway.hedging_enabled = False
        elif roi < 0:  # Costing more than saving
            logger.warning("Hedging has negative ROI, disabling")
            model_gateway.hedging_enabled = False
```

---

## Summary & Implementation Priorities

### CRITICAL (Week 1-4)
1. Redis segregation
2. Event-loop separation
3. Distributed semaphores
4. Canary deployments
5. Tool-call security

### HIGH (Week 5-8)
1. Distributed tracing
2. SLO dashboards
3. Incident automation
4. Worker durability
5. Semantic cache v2

### MEDIUM (Week 9-12)
1. Multi-model routing
2. Zero-trust implementation
3. Cost optimization
4. Multi-region setup
5. Advanced observability

**Total effort:** 12 week sprint, $500k infrastructure investment, 4 principal engineers

---

