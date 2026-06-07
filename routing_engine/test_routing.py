"""
Quick validation: imports and logic only (no daemon threads).
"""
import sys
sys.path.insert(0, r'c:\Users\omkar\OneDrive\Desktop\Agent_Promte')
import logging
logging.disable(logging.WARNING)  # suppress CB log output

# ── Test providers ──────────────────────────────────────────────────────────
from routing_engine.providers import list_providers, Capability, PROVIDER_REGISTRY
providers = list_providers()
assert len(PROVIDER_REGISTRY) >= 9, f"Expected at least 9 providers, got {len(PROVIDER_REGISTRY)}"
print(f"[OK] Provider registry: {len(PROVIDER_REGISTRY)} providers")

# ── Test capability filter ───────────────────────────────────────────────────
vision_providers = list_providers(capability=Capability.IMAGE_UNDERSTANDING)
assert len(vision_providers) >= 2, "Expected at least 2 vision-capable providers"
print(f"[OK] Vision-capable providers: {[p.id for p in vision_providers]}")

# ── Test circuit breaker ─────────────────────────────────────────────────────
from routing_engine.circuit_breaker import circuit_registry, CircuitState
cb = circuit_registry.get("openai-gpt4o")
assert cb.state == CircuitState.CLOSED, "Expected CLOSED initially"
for i in range(5):
    cb.record_failure("test")
assert cb.state == CircuitState.OPEN, "Expected OPEN after 5 failures"
cb.force_close()
assert cb.state == CircuitState.CLOSED, "Expected CLOSED after reset"
print("[OK] Circuit breaker: CLOSED -> OPEN (5 failures) -> CLOSED (reset)")

# ── Test token budget ────────────────────────────────────────────────────────
from routing_engine.token_budget import token_budget_manager, BudgetAction
action = token_budget_manager.check_and_consume(
    entity_id="global",
    estimated_input_tokens=100,
    estimated_output_tokens=200,
    cost_usd=0.001,
)
assert action in (BudgetAction.ALLOW, BudgetAction.WARN), f"Unexpected action: {action}"
print(f"[OK] Token budget: action={action.value}")

# ── Test inference cache ─────────────────────────────────────────────────────
from routing_engine.inference_cache import inference_cache
key = inference_cache.build_cache_key(
    model="gpt4o",
    messages=[{"role": "user", "content": "Hello"}],
    temperature=0.0,
)
assert len(key) == 64, f"Expected 64-char SHA-256, got {len(key)}"
print(f"[OK] Cache key: {key[:16]}...")

# Store and retrieve
inference_cache.set(
    key=key, response={"content": "Hi there!"},
    provider_id="openai-gpt4o", model="gpt4o",
    input_tokens=10, output_tokens=5, cost_usd=0.0001,
)
entry = inference_cache.get(key)
assert entry is not None, "Cache entry not found after set()"
assert entry.response["content"] == "Hi there!"
print(f"[OK] Cache store+retrieve: hit_count={entry.hit_count}")

# ── Test telemetry ────────────────────────────────────────────────────────────
from routing_engine.telemetry import routing_telemetry, RoutingEvent, RoutingOutcome, new_request_id
import time

event = RoutingEvent(
    request_id=new_request_id(),
    ts=time.time(),
    user_id="test_user",
    org_id="test_org",
    selected_provider="openai-gpt4o",
    candidate_providers=["openai-gpt4o", "google-gemini-flash"],
    routing_strategy="hybrid",
    outcome=RoutingOutcome.SUCCESS,
    latency_ms=820.0,
    input_tokens=100,
    output_tokens=200,
    cost_usd=0.0042,
)
routing_telemetry.record_event(event)
stats = routing_telemetry.global_stats()
assert stats["total_requests"] >= 1
print(f"[OK] Telemetry: total_requests={stats['total_requests']}, cost=${stats['total_cost_usd']:.4f}")

# ── Test routing engine (without daemon) ──────────────────────────────────────
from routing_engine.providers import list_providers as _lp, Capability as Cap
from routing_engine.engine import RoutingRequest, RoutingStrategy, ProviderSelector

req = RoutingRequest(
    messages=[{"role": "user", "content": "Hello"}],
    strategy=RoutingStrategy.HYBRID,
    required_capabilities=[Cap.CHAT, Cap.TEXT_GENERATION],
    user_id="test_user",
    temperature=0.0,
    max_tokens=256,
    estimated_input_tokens=50,
    estimated_output_tokens=100,
)

selector = ProviderSelector()
eligible = selector.filter_eligible(req)
assert len(eligible) > 0, "No eligible providers!"
selected, fallback = selector.select(eligible, req)
assert selected is not None, "No provider selected!"
print(f"[OK] Provider selection: selected={selected.id}, fallback_count={len(fallback)}")

# Test cost-optimized
req.strategy = RoutingStrategy.COST_OPTIMIZED
selected_cheap, _ = selector.select(eligible, req)
print(f"[OK] Cost-optimized: selected={selected_cheap.id} (${selected_cheap.costIn} in/MTok)")

# Test latency-optimized
req.strategy = RoutingStrategy.LATENCY_OPTIMIZED
selected_fast, _ = selector.select(eligible, req)
print(f"[OK] Latency-optimized: selected={selected_fast.id} (p50={selected_fast.sla.p50_latency_ms}ms)")

# ── Test fallback chain ────────────────────────────────────────────────────────
from routing_engine.circuit_breaker import circuit_registry as cr
from routing_engine.providers import get_provider

# Trip first 2 providers in premium chain
premium_chain = ["openai-gpt4o", "anthropic-claude-sonnet"]
for pid in premium_chain:
    for _ in range(5):
        cr.get(pid).record_failure("simulated")

req.strategy = RoutingStrategy.HYBRID
eligible_after_trip = selector.filter_eligible(req)
open_ids = {pid for pid in premium_chain if cr.get(pid).state.value == "open"}
for pid in open_ids:
    assert pid not in [p.id for p in eligible_after_trip], f"{pid} should be filtered out"
print(f"[OK] Fallback active: {open_ids} excluded from eligible set")

# Reset
for pid in premium_chain:
    cr.get(pid).force_close()

print()
print("=" * 55)
print("  ALL TESTS PASSED — Routing Engine Validated")
print("=" * 55)
