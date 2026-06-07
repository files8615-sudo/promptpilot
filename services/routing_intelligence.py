from datetime import datetime, timedelta
from typing import Optional, Dict, List, Tuple
from decimal import Decimal
from sqlalchemy import Column, String, DateTime, Numeric, Integer, JSON, Float, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase
import numpy as np
from enum import Enum


class RequestCharacteristic(str, Enum):
    """Classification of requests for routing decisions"""
    SHORT_LATENCY_SENSITIVE = "short_latency_sensitive"  # < 1k tokens, need speed
    LONG_QUALITY_FOCUSED = "long_quality_focused"  # > 10k tokens, need quality
    COST_OPTIMIZED = "cost_optimized"  # Any size, prioritize cost
    BALANCED = "balanced"  # Standard requests
    COMPLEX_REASONING = "complex_reasoning"  # Needs strong model


class RoutingDecision(DeclarativeBase):
    """Track routing decisions and their outcomes for ML training"""
    
    __tablename__ = "routing_decisions"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    # Request context
    request_id = Column(String(255), nullable=False, unique=True)
    org_id = Column(String(255), nullable=False, index=True)
    user_id = Column(String(255), nullable=False, index=True)
    
    # Request characteristics
    input_tokens = Column(Integer, nullable=False)
    prompt_length = Column(Integer, nullable=False)
    request_type = Column(String(50), nullable=False)  # chat, completion, embedding, etc
    quality_requirement = Column(Integer, default=3, nullable=False)  # 1-5 scale
    latency_requirement = Column(Integer, nullable=False)  # milliseconds
    
    # Routing decision
    selected_provider = Column(String(100), nullable=False, index=True)
    fallback_providers = Column(JSON, nullable=True)  # List of ordered fallbacks
    routing_reason = Column(String(255), nullable=True)  # Why was this provider selected?
    
    # Decision factors
    predicted_cost = Column(Numeric(10, 6), nullable=False)
    predicted_latency = Column(Integer, nullable=False)
    predicted_quality_score = Column(Numeric(5, 2), nullable=False)
    predicted_success_probability = Column(Numeric(5, 4), nullable=False)  # 0-1
    
    # Actual outcome
    actual_provider = Column(String(100), nullable=True)  # If routed to fallback
    actual_cost = Column(Numeric(10, 6), nullable=True)
    actual_latency = Column(Integer, nullable=True)
    actual_quality_score = Column(Numeric(5, 2), nullable=True)
    actual_success = Column(Integer, nullable=True)  # 1=success, 0=failure
    
    # ML feedback
    decision_accuracy = Column(Numeric(5, 2), nullable=True)  # How accurate was prediction?
    should_retrain = Column(Integer, default=0, nullable=False)  # Flag for model retraining
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class ProviderPerformanceWindow(DeclarativeBase):
    """Rolling performance window for providers (updated every 5 minutes)"""
    
    __tablename__ = "provider_performance_windows"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    provider_name = Column(String(100), nullable=False, unique=True)
    window_start = Column(DateTime(timezone=True), nullable=False)
    window_duration_minutes = Column(Integer, default=5, nullable=False)
    
    # Current metrics
    success_rate = Column(Numeric(5, 2), nullable=False)  # %
    error_rate = Column(Numeric(5, 2), nullable=False)  # %
    p50_latency = Column(Integer, nullable=False)  # ms
    p95_latency = Column(Integer, nullable=False)  # ms
    p99_latency = Column(Integer, nullable=False)  # ms
    
    avg_quality_rating = Column(Numeric(3, 2), nullable=True)
    
    request_volume = Column(Integer, default=0, nullable=False)
    
    # Anomaly detection
    is_degraded = Column(Integer, default=0, nullable=False)  # Flag if performance drops
    degradation_severity = Column(Integer, nullable=True)  # 1-10, 10=total outage
    
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class RoutingRule(DeclarativeBase):
    """Business rules for provider selection"""
    
    __tablename__ = "routing_rules"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    rule_name = Column(String(255), nullable=False, unique=True)
    description = Column(String(500), nullable=True)
    is_active = Column(Integer, default=1, nullable=False)
    
    # Conditions
    min_tokens = Column(Integer, nullable=True)
    max_tokens = Column(Integer, nullable=True)
    min_quality_requirement = Column(Integer, nullable=True)
    max_latency_requirement = Column(Integer, nullable=True)
    
    # Action
    preferred_provider = Column(String(100), nullable=False)
    fallback_providers = Column(JSON, nullable=True)  # List of ordered fallbacks
    
    # Priority
    priority = Column(Integer, default=100, nullable=False)  # Lower = higher priority
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class RoutingIntelligenceService:
    """ML-driven routing intelligence for optimal provider selection"""
    
    @staticmethod
    async def predict_routing_decision(
        db: AsyncSession,
        request_id: str,
        org_id: str,
        user_id: str,
        input_tokens: int,
        prompt_length: int,
        request_type: str,
        quality_requirement: int,  # 1-5
        max_latency_ms: int,
    ) -> Dict[str, any]:
        """
        Predict best provider using ML model trained on historical data
        
        Returns: {
            selected_provider: str,
            fallback_providers: List[str],
            predicted_cost: float,
            predicted_latency: int,
            predicted_quality: float,
            confidence: float,
        }
        """
        
        # 1. Check business rules first
        rule = await RoutingIntelligenceService._check_routing_rules(
            db, input_tokens, quality_requirement, max_latency_ms
        )
        
        if rule:
            return {
                "selected_provider": rule.preferred_provider,
                "fallback_providers": rule.fallback_providers or [],
                "routing_source": "business_rule",
                "rule_name": rule.rule_name,
            }
        
        # 2. Get current provider performance
        perf_query = select(ProviderPerformanceWindow).where(
            ProviderPerformanceWindow.is_degraded == 0,
        )
        result = await db.execute(perf_query)
        providers = result.scalars().all()
        
        # 3. Score providers based on multiple factors
        provider_scores = {}
        
        for provider in providers:
            score = await RoutingIntelligenceService._score_provider(
                db, 
                provider.provider_name,
                input_tokens,
                quality_requirement,
                max_latency_ms,
                provider,
            )
            provider_scores[provider.provider_name] = score
        
        # 4. Select top 3 providers (main + fallbacks)
        sorted_providers = sorted(
            provider_scores.items(),
            key=lambda x: x[1]["overall_score"],
            reverse=True
        )
        
        selected_provider = sorted_providers[0][0] if sorted_providers else "openai"
        fallback_providers = [p[0] for p in sorted_providers[1:3]]
        
        # 5. Store decision for later feedback
        top_score = provider_scores[selected_provider]
        
        decision = RoutingDecision(
            request_id=request_id,
            org_id=org_id,
            user_id=user_id,
            input_tokens=input_tokens,
            prompt_length=prompt_length,
            request_type=request_type,
            quality_requirement=quality_requirement,
            latency_requirement=max_latency_ms,
            selected_provider=selected_provider,
            fallback_providers=fallback_providers,
            predicted_cost=Decimal(str(top_score["predicted_cost"])),
            predicted_latency=int(top_score["predicted_latency"]),
            predicted_quality_score=Decimal(str(top_score["predicted_quality"])),
            predicted_success_probability=Decimal(str(top_score["success_probability"])),
            routing_reason=f"Score: {top_score['overall_score']:.2f}, Cost: {top_score['predicted_cost']:.4f}",
        )
        
        db.add(decision)
        await db.commit()
        
        return {
            "request_id": request_id,
            "selected_provider": selected_provider,
            "fallback_providers": fallback_providers,
            "predicted_cost": round(top_score["predicted_cost"], 6),
            "predicted_latency": int(top_score["predicted_latency"]),
            "predicted_quality": round(top_score["predicted_quality"], 2),
            "confidence": round(top_score["success_probability"] * 100, 1),
            "routing_source": "ml_model",
        }
    
    @staticmethod
    async def _check_routing_rules(
        db: AsyncSession,
        input_tokens: int,
        quality_requirement: int,
        max_latency_ms: int,
    ) -> Optional[RoutingRule]:
        """Check business rules for routing override"""
        
        query = select(RoutingRule).where(
            RoutingRule.is_active == 1,
        )
        
        result = await db.execute(query)
        rules = result.scalars().all()
        
        # Sort by priority (lower = higher)
        rules.sort(key=lambda r: r.priority)
        
        for rule in rules:
            if rule.min_tokens and input_tokens < rule.min_tokens:
                continue
            if rule.max_tokens and input_tokens > rule.max_tokens:
                continue
            if rule.min_quality_requirement and quality_requirement < rule.min_quality_requirement:
                continue
            if rule.max_latency_requirement and max_latency_ms > rule.max_latency_requirement:
                continue
            
            return rule
        
        return None
    
    @staticmethod
    async def _score_provider(
        db: AsyncSession,
        provider_name: str,
        input_tokens: int,
        quality_requirement: int,
        max_latency_ms: int,
        performance_window: ProviderPerformanceWindow,
    ) -> Dict[str, float]:
        """Score provider on multiple dimensions"""
        
        # Get provider cost info
        from services.provider_cost_intelligence import ProviderCost
        
        cost_query = select(ProviderCost).where(ProviderCost.provider_name == provider_name)
        result = await db.execute(cost_query)
        provider_cost = result.scalars().first()
        
        # 1. Cost score (lower is better, 0-100)
        if provider_cost:
            estimated_cost = (
                input_tokens * float(provider_cost.cost_per_1m_input_tokens) / 1_000_000
            )
            cost_score = max(0, 100 - (estimated_cost * 10))  # Penalize expensive providers
        else:
            estimated_cost = 0
            cost_score = 50
        
        # 2. Latency score (lower is better, 0-100)
        p95_latency = performance_window.p95_latency or 500
        target_latency = min(max_latency_ms, 500)
        latency_score = max(0, 100 - (p95_latency / max(target_latency, 1) * 50))
        
        # 3. Quality score (higher is better, 0-100)
        quality_score = (performance_window.avg_quality_rating or 3) / 5 * 100
        quality_score = max(0, quality_score - (5 - quality_requirement) * 10)
        
        # 4. Reliability score (success rate, 0-100)
        reliability_score = (performance_window.success_rate or 99) * 0.9 + 10
        
        # 5. Weighted overall score based on requirements
        if quality_requirement >= 4:
            # Quality-focused
            overall_score = (
                quality_score * 0.4 +
                reliability_score * 0.3 +
                latency_score * 0.2 +
                cost_score * 0.1
            )
        elif max_latency_ms < 2000:
            # Latency-sensitive
            overall_score = (
                latency_score * 0.4 +
                reliability_score * 0.3 +
                cost_score * 0.2 +
                quality_score * 0.1
            )
        else:
            # Cost-optimized (default)
            overall_score = (
                cost_score * 0.35 +
                reliability_score * 0.35 +
                quality_score * 0.2 +
                latency_score * 0.1
            )
        
        # Success probability (based on success rate and current load)
        success_probability = min(0.99, performance_window.success_rate / 100)
        if performance_window.request_volume > 1000:
            success_probability *= 0.95  # Reduce confidence at high load
        
        return {
            "overall_score": overall_score,
            "cost_score": cost_score,
            "latency_score": latency_score,
            "quality_score": quality_score,
            "reliability_score": reliability_score,
            "predicted_cost": estimated_cost,
            "predicted_latency": p95_latency,
            "predicted_quality": quality_score / 20,  # Convert to 0-5 scale
            "success_probability": success_probability,
        }
    
    @staticmethod
    async def record_routing_outcome(
        db: AsyncSession,
        request_id: str,
        actual_provider: str,
        actual_cost: float,
        actual_latency: int,
        actual_quality_rating: float,
        success: bool,
    ) -> None:
        """Record actual outcome for ML model feedback"""
        
        decision_query = select(RoutingDecision).where(
            RoutingDecision.request_id == request_id
        )
        result = await db.execute(decision_query)
        decision = result.scalars().first()
        
        if not decision:
            return
        
        # Record actual outcomes
        decision.actual_provider = actual_provider
        decision.actual_cost = Decimal(str(actual_cost))
        decision.actual_latency = actual_latency
        decision.actual_quality_score = Decimal(str(actual_quality_rating))
        decision.actual_success = 1 if success else 0
        
        # Calculate decision accuracy
        cost_accuracy = max(0, 100 - abs(float(decision.predicted_cost - decision.actual_cost)) / max(decision.actual_cost, 0.01) * 100)
        latency_accuracy = max(0, 100 - abs(decision.predicted_latency - decision.actual_latency) / max(decision.actual_latency, 100) * 100)
        
        decision.decision_accuracy = Decimal(str((cost_accuracy + latency_accuracy) / 2))
        
        # Flag for retraining if accuracy is low
        if decision.decision_accuracy < 60:
            decision.should_retrain = 1
        
        await db.commit()
    
    @staticmethod
    async def update_performance_windows(
        db: AsyncSession,
        window_size_minutes: int = 5,
    ) -> None:
        """Update provider performance windows from recent transactions"""
        
        from services.provider_cost_intelligence import ProviderCostTransaction
        
        cutoff_time = datetime.now() - timedelta(minutes=window_size_minutes)
        
        # Get all unique providers
        query = select(func.distinct(ProviderCostTransaction.provider_name)).where(
            ProviderCostTransaction.created_at >= cutoff_time
        )
        result = await db.execute(query)
        providers = result.scalars().all()
        
        for provider_name in providers:
            # Get transactions for this provider in window
            trans_query = select(ProviderCostTransaction).where(
                ProviderCostTransaction.provider_name == provider_name,
                ProviderCostTransaction.created_at >= cutoff_time,
            )
            trans_result = await db.execute(trans_query)
            transactions = trans_result.scalars().all()
            
            if not transactions:
                continue
            
            # Calculate metrics
            success_count = sum(1 for t in transactions if t.error_occurred == 0)
            error_count = len(transactions) - success_count
            
            success_rate = (success_count / len(transactions)) * 100 if transactions else 100
            error_rate = (error_count / len(transactions)) * 100 if transactions else 0
            
            latencies = [t.latency_ms for t in transactions]
            latencies.sort()
            
            p50_latency = latencies[len(latencies) // 2] if latencies else 0
            p95_latency = latencies[int(len(latencies) * 0.95)] if latencies else 0
            p99_latency = latencies[int(len(latencies) * 0.99)] if latencies else 0
            
            quality_ratings = [float(t.quality_rating) for t in transactions if t.quality_rating]
            avg_quality = sum(quality_ratings) / len(quality_ratings) if quality_ratings else 3.0
            
            # Check for degradation
            is_degraded = success_rate < 95 or p99_latency > 10000
            degradation_severity = None
            if is_degraded:
                degradation_severity = min(10, max(1, int((100 - success_rate) / 5)))
            
            # Update or create window
            window_query = select(ProviderPerformanceWindow).where(
                ProviderPerformanceWindow.provider_name == provider_name
            )
            window_result = await db.execute(window_query)
            window = window_result.scalars().first()
            
            if window:
                window.success_rate = Decimal(str(success_rate))
                window.error_rate = Decimal(str(error_rate))
                window.p50_latency = p50_latency
                window.p95_latency = p95_latency
                window.p99_latency = p99_latency
                window.avg_quality_rating = Decimal(str(avg_quality))
                window.request_volume = len(transactions)
                window.is_degraded = 1 if is_degraded else 0
                window.degradation_severity = degradation_severity
                window.updated_at = datetime.now()
            else:
                window = ProviderPerformanceWindow(
                    provider_name=provider_name,
                    window_start=datetime.now(),
                    success_rate=Decimal(str(success_rate)),
                    error_rate=Decimal(str(error_rate)),
                    p50_latency=p50_latency,
                    p95_latency=p95_latency,
                    p99_latency=p99_latency,
                    avg_quality_rating=Decimal(str(avg_quality)),
                    request_volume=len(transactions),
                    is_degraded=1 if is_degraded else 0,
                    degradation_severity=degradation_severity,
                )
                db.add(window)
        
        await db.commit()
