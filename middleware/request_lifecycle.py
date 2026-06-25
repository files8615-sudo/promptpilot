import json
import logging
import time
import uuid
import asyncio
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp
from fastapi import Request

from database.models import AsyncSessionLocal, User
from services.auth_service import resolve_local_user_id_from_sub
from services.plan_enforcement import resolve_user_plan, enforce_plan, store_plan_ctx_on_request
from services.semantic_cache import get_multi_layer_cache
from services.billing_event_bus import get_billing_event_bus, UsageCompletedEvent
from services.redis_client_wrapper import get_redis_wrapper

logger = logging.getLogger(__name__)

class RequestLifecycleMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp):
        super().__init__(app)

    async def dispatch(self, request: Request, call_next):
        import os as _os
        # 1. Trace ID
        trace_id = request.headers.get("x-trace-id") or request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.trace_id = trace_id

        path = request.url.path
        # Only intercept target optimization and completions paths
        if path not in ("/v1/chat/completions", "/v1/optimize", "/analyze-prompt"):
            response = await call_next(request)
            try:
                response.headers["X-Trace-ID"] = trace_id
            except Exception:
                pass
            return response

        # 2. Loadtest-bypass short-circuit — mirrors ZeroTrustMiddleware detection.
        # Skips auth/plan-enforcement so the route handler can exercise its own
        # policy pipeline (including the org-membership RBAC check).
        # This path is only reachable in non-production environments.
        _bypass_enabled = (
            _os.getenv("ENABLE_LOADTEST_BYPASS", "false").strip().lower() in {"1", "true", "yes", "on"}
        )
        _env_val = (_os.getenv("ENV") or _os.getenv("APP_ENV") or "").strip().lower()
        _client_host = request.client.host if request.client else ""
        _is_loadtest_bypass = (
            _bypass_enabled
            and _env_val in {"development", "dev", "local", "test"}
            and _client_host in {"127.0.0.1", "::1", "localhost", "testclient"}
            and request.headers.get("X-Loadtest-Bypass", "").strip() == "1"
        )
        if _is_loadtest_bypass:
            response = await call_next(request)
            try:
                response.headers["X-Trace-ID"] = trace_id
            except Exception:
                pass
            return response

        # Read and cache request body so downstream handlers can read it
        body_bytes = await request.body()
        request.state.body_bytes = body_bytes
        
        async def receive():
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        request._receive = receive

        # Parse body
        try:
            body = json.loads(body_bytes.decode()) if body_bytes else {}
        except Exception:
            body = {}

        # 2. Speculative Auth — trust ZeroTrustMiddleware's request.state.auth.
        # NEVER re-resolve credentials here; that caused dual-auth races where
        # ZeroTrustMiddleware used ApiKey (SHA-256) while this path used
        # the deprecated plaintext User.api_key column, potentially returning
        # different user_ids for the same credential.
        async def resolve_auth_and_plan():
            user_id = None
            username = None
            org_id = None

            # Primary: use AuthContext already validated by ZeroTrustMiddleware.
            auth_ctx = getattr(request.state, "auth", None)
            if auth_ctx and getattr(auth_ctx, "user_id", None):
                username = auth_ctx.user_id  # Supabase UUID or local username

            async with AsyncSessionLocal() as db:
                if username:
                    user_id = await resolve_local_user_id_from_sub(db, username)

                    # Extract org_id from JWT claims already decoded by ZeroTrust
                    import auth as _auth_mod
                    auth_hdr = request.headers.get("authorization", "")
                    if auth_hdr.lower().startswith("bearer "):
                        token = auth_hdr.split(None, 1)[1]
                        if not token.startswith("sk-opt-"):
                            payload = await _auth_mod.verify_token(token)
                            if payload:
                                org_id_str = _auth_mod.extract_tenant_from_payload(payload)
                                if org_id_str:
                                    try:
                                        org_id = int(org_id_str)
                                    except (ValueError, TypeError):
                                        pass

                # Guest provisioning: only for unauthenticated calls to
                # endpoints that explicitly allow guest quota tracking.
                if not user_id and path in ("/v1/optimize", "/analyze-prompt"):
                    import re as _re
                    raw_host = request.client.host if request.client else "unknown"
                    # Sanitize: allow only valid IP/hostname characters; strip everything else.
                    # This prevents username collisions via spoofed X-Forwarded-For or exotic
                    # client addresses that could match real account names or inject control chars.
                    sanitized_host = _re.sub(r"[^a-zA-Z0-9.\-:]", "_", raw_host)[:45]
                    username = f"guest::ip::{sanitized_host}"
                    user_id = await resolve_local_user_id_from_sub(db, username)

            if user_id:
                plan_code = await resolve_user_plan(str(user_id))
            else:
                plan_code = "free"

            return user_id, username, org_id, plan_code

        auth_task = asyncio.create_task(resolve_auth_and_plan())

        # Start speculative embedding computation
        cache = get_multi_layer_cache()
        model_name = body.get("model", "gpt-4o-mini")
        prompt = ""
        if path == "/v1/chat/completions":
            messages = body.get("messages", [])
            if messages:
                prompt = "\n".join([f"{m.get('role')}: {m.get('content')}" for m in messages])
        else:
            prompt = body.get("raw_prompt", "")

        embedding_task = None
        if prompt and not body.get("bypass_cache", False):
            import hashlib
            prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]
            embedding_task = asyncio.create_task(
                cache.semantic_cache._embedder.embed_cached(prompt, prompt_hash)
            )

        # Wait for auth resolution (and embedding prewarming)
        gather_res = await asyncio.gather(auth_task, embedding_task or asyncio.sleep(0), return_exceptions=True)

        auth_res = gather_res[0]
        if isinstance(auth_res, Exception):
            logger.exception("Error in auth resolution: %s", auth_res)
            return JSONResponse(status_code=500, content={"error": "internal_error", "message": "Failed to resolve auth"})

        user_id, username, org_id, plan_code = auth_res
        if not user_id:
            return JSONResponse(status_code=401, content={"error": "unauthorized", "message": "Invalid credentials"})

        request.state.user_id = user_id
        request.state.username = username
        request.state.organization_id = org_id
        request.state.plan_code = plan_code

        # Check BYOK availability — reuse the existing DB session from auth_task
        # by opening a short-lived session here (separate concern, minimal cost).
        using_byok = False
        try:
            async with AsyncSessionLocal() as _byok_db:
                from database.models import UserProviderKey
                from sqlalchemy import select
                stmt = select(UserProviderKey).where(UserProviderKey.user_id == user_id)
                res = await _byok_db.execute(stmt)
                using_byok = res.scalars().first() is not None  # avoid loading all rows
        except Exception:
            pass  # BYOK unavailable → treat as no custom keys

        # Speculative parallel execution of plan enforcement and cache lookup
        async def run_plan_enforcement():
            return await enforce_plan(
                user_id=str(user_id),
                quota_type="messages" if path == "/v1/chat/completions" else "developer",
                plan_code=plan_code,
                using_byok=using_byok,
                raise_on_block=True
            )

        async def run_cache_lookup():
            if prompt and not body.get("bypass_cache", False):
                workspace_id = body.get("workspace_id") or request.query_params.get("workspace_id")
                if workspace_id:
                    try:
                        workspace_id = int(workspace_id)
                    except ValueError:
                        workspace_id = None
                return await cache.lookup(
                    prompt=prompt,
                    user_id=str(user_id),
                    org_id=org_id or 0,
                    mode=body.get("mode", "auto") if path == "/v1/chat/completions" else body.get("target_mode", "auto"),
                    workspace_id=workspace_id
                )
            return None

        enforce_task = asyncio.create_task(run_plan_enforcement())
        lookup_task = asyncio.create_task(run_cache_lookup())

        enforce_res, lookup_res = await asyncio.gather(enforce_task, lookup_task, return_exceptions=True)

        # Enforce quota/limit block first (if applicable)
        if isinstance(enforce_res, Exception):
            return JSONResponse(
                status_code=getattr(enforce_res, "status_code", 402),
                content={"error": "payment_required", "message": str(getattr(enforce_res, "detail", enforce_res))}
            )

        # FIX-GAP2: Attach the PlanContext to request.state so route handlers
        # can read it directly without calling enforce_plan() a second time.
        if not isinstance(enforce_res, Exception):
            store_plan_ctx_on_request(request, enforce_res)

        cache_hit = False
        cached_response = None
        if lookup_res and not isinstance(lookup_res, Exception) and lookup_res:
            cache_hit = True
            cached_response = lookup_res.get("response")

        if cache_hit and cached_response:
            # Emit usage event for cache hit
            redis = get_redis_wrapper()
            bus = await get_billing_event_bus(redis.get_raw_client())
            
            event = UsageCompletedEvent(
                request_id=f"req-cache-{uuid.uuid4()}",
                user_id=str(user_id),
                provider="cache",
                model=model_name,
                input_tokens=len(prompt) // 4,
                output_tokens=0,
                cached_tokens=len(prompt) // 4,
                estimated_cost_usd="0.0",
                energy_points_used="0.0",
                route_tier="cheap",
                cache_layer_hit=lookup_res.get("layer", "L1"),
                latency_ms=0,
                reservation_id=None,
                client_request_id=None,
                org_id=org_id,
                tokens_in=len(prompt) // 4,
                tokens_out=0,
                cache_hit=True,
                fallback_used=False,
                credits_charged=0.0,
                timestamp=time.time()
            )
            await bus.publish_usage_completed(event)

            # Return cached response directly!
            if path == "/v1/chat/completions":
                res_content = {
                    "id": f"chatcmpl-cached-{uuid.uuid4()}",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": model_name,
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": cached_response if isinstance(cached_response, str) else cached_response.get("choices", [{}])[0].get("message", {}).get("content", "")
                            },
                            "finish_reason": "stop"
                        }
                    ],
                    "usage": {
                        "prompt_tokens": len(prompt) // 4,
                        "completion_tokens": 0,
                        "total_tokens": len(prompt) // 4
                    }
                }
                return JSONResponse(content=res_content, headers={"X-Cache": "HIT", "X-Trace-ID": trace_id})
            else:
                return JSONResponse(content=cached_response, headers={"X-Cache": "HIT", "X-Trace-ID": trace_id})

        # 6. Timeout and Provider Failover Execution
        # REQUEST_TIMEOUT_SECONDS defaults to 60s — LLM inference (especially
        # on /analyze-prompt with multi-iteration optimization) legitimately
        # takes 30–50s under normal load.  The previous 30s limit was causing
        # false 504s.  Operators can lower this per-environment via the env var.
        _timeout = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "60"))
        start_time = time.perf_counter()
        try:
            response = await asyncio.wait_for(call_next(request), timeout=_timeout)
        except asyncio.TimeoutError:
            logger.error(
                "Request lifecycle timeout occurred on path=%s timeout=%.0fs",
                path, _timeout,
            )
            return JSONResponse(
                status_code=504,
                content={"error": "gateway_timeout", "message": "Upstream provider execution timed out"},
            )
        except Exception as exc:
            logger.exception("Provider execution failed: %s", exc)
            return JSONResponse(status_code=502, content={"error": "provider_error", "message": str(exc)})

        duration_ms = int((time.perf_counter() - start_time) * 1000)
        logger.info("RequestLifecycle: path=%s user_id=%s duration_ms=%d", path, user_id, duration_ms)
        
        # FIX-ISSUE4: Atomically increment BYOK Free counter after successful response.
        # This runs AFTER the response is complete, ensuring the counter is incremented
        # even if the route handler crashed after enforce_plan() returned.
        # Only increment when:
        # - request.state.plan_ctx is set
        # - plan_ctx.plan_code == "free"
        # - plan_ctx.using_byok == True
        # - HTTP response status code is < 400 (success)
        plan_ctx = getattr(request.state, "plan_ctx", None)
        if (
            plan_ctx
            and plan_ctx.plan_code == "free"
            and plan_ctx.using_byok
            and response.status_code < 400
        ):
            # Import here to avoid circular dependency
            from services.plan_enforcement import increment_byok_free_counter
            try:
                await increment_byok_free_counter(str(user_id))
                logger.debug("BYOK Free counter incremented for user_id=%s", user_id)
            except Exception as inc_exc:
                # Non-fatal: log but don't disrupt the response
                logger.warning(
                    "Failed to increment BYOK counter for user %s: %s",
                    user_id, inc_exc,
                )
        
        try:
            response.headers["X-Trace-ID"] = trace_id
        except Exception:
            pass
        return response
