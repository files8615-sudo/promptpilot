from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List
from decimal import Decimal
from sqlalchemy import Column, String, DateTime, Numeric, Integer, JSON, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase


class ProviderCost(DeclarativeBase):
    """Track per-provider costs and billing metrics"""
    
    __tablename__ = "provider_costs"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    provider_name = Column(String(100), nullable=False, index=True)  # openai, anthropic, glm, minimax
    provider_key = Column(String(100), nullable=False, unique=True)  # For API calls
    
    # Cost metrics (per 1M tokens)
    cost_per_1m_input_tokens = Column(Numeric(10, 6), nullable=False)
    cost_per_1m_output_tokens = Column(Numeric(10, 6), nullable=False)
    cost_currency = Column(String(3), default='INR', nullable=False)
    
    # Performance metrics
    avg_latency_ms = Column(Integer, nullable=True)  # Average response time
    success_rate = Column(Numeric(5, 2), default=100, nullable=False)  # 0-100%
    uptime_percent = Column(Numeric(5, 2), default=99.9, nullable=False)
    
    # Limits
    max_requests_per_minute = Column(Integer, nullable=True)
    max_tokens_per_request = Column(Integer, nullable=True)
    
    # Availability
    is_enabled = Column(Integer, default=1, nullable=False)
    is_fallback = Column(Integer, default=0, nullable=False)  # Use as fallback only
    
    # Tracking
    monthly_spend = Column(Numeric(12, 2), default=0, nullable=False)  # INR spent this month
    monthly_tokens_used = Column(Integer, default=0, nullable=False)
    total_spend_lifetime = Column(Numeric(12, 2), default=0, nullable=False)
    
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ProviderCostTransaction(DeclarativeBase):
    """Detailed transaction log for cost tracking"""
    
    __tablename__ = "provider_cost_transactions"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    provider_name = Column(String(100), nullable=False, index=True)
    request_id = Column(String(255), nullable=False, unique=True)
    
    # Token usage
    input_tokens = Column(Integer, nullable=False)
    output_tokens = Column(Integer, nullable=False)
    total_tokens = Column(Integer, nullable=False)
    
    # Cost calculation
    input_cost = Column(Numeric(10, 6), nullable=False)  # INR
    output_cost = Column(Numeric(10, 6), nullable=False)  # INR
    total_cost = Column(Numeric(10, 6), nullable=False)  # INR
    
    # Performance
    latency_ms = Column(Integer, nullable=False)
    tokens_per_second = Column(Numeric(10, 2), nullable=False)
    
    # User context
    org_id = Column(String(255), nullable=False, index=True)
    user_id = Column(String(255), nullable=False, index=True)
    
    # Quality score
    quality_rating = Column(Integer, nullable=True)  # 1-5 stars
    error_occurred = Column(Integer, default=0, nullable=False)
    error_message = Column(String(255), nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class ProviderEfficiencyScore(DeclarativeBase):
    """Daily efficiency scores combining cost, speed, and quality"""
    
    __tablename__ = "provider_efficiency_scores"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    provider_name = Column(String(100), nullable=False, unique=True)
    score_date = Column(DateTime(timezone=True), nullable=False)
    
    # Composite score (0-100)
    efficiency_score = Column(Numeric(5, 2), nullable=False)
    
    # Component scores
    cost_efficiency_score = Column(Numeric(5, 2), nullable=False)  # Lower cost = higher score
    speed_score = Column(Numeric(5, 2), nullable=False)  # Faster = higher score
    quality_score = Column(Numeric(5, 2), nullable=False)  # Higher quality = higher score
    reliability_score = Column(Numeric(5, 2), nullable=False)  # Higher uptime = higher score
    
    # Supporting metrics
    avg_cost_per_token = Column(Numeric(10, 8), nullable=False)
    avg_latency_ms = Column(Integer, nullable=False)
    success_rate = Column(Numeric(5, 2), nullable=False)
    avg_quality_rating = Column(Numeric(3, 2), nullable=False)
    
    # Request volume for normalization
    request_count = Column(Integer, default=0, nullable=False)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ProviderCostService:
    """Service for managing provider costs and optimizing routing"""
    
    @staticmethod
    async def record_transaction(
        db: AsyncSession,
        provider_name: str,
        request_id: str,
        org_id: str,
        user_id: str,
        input_tokens: int,
        output_tokens: int,
        cost_per_1m_input: Decimal,
        cost_per_1m_output: Decimal,
        latency_ms: int,
        success: bool = True,
        error_message: Optional[str] = None,
        quality_rating: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Record a provider API call and calculate costs"""
        
        total_tokens = input_tokens + output_tokens
        
        # Calculate costs (convert to INR)
        input_cost = Decimal(input_tokens) * cost_per_1m_input / Decimal(1_000_000)
        output_cost = Decimal(output_tokens) * cost_per_1m_output / Decimal(1_000_000)
        total_cost = input_cost + output_cost
        
        tokens_per_sec = Decimal(total_tokens) / max(Decimal(latency_ms) / 1000, Decimal(0.001))
        
        # Record transaction
        transaction = ProviderCostTransaction(
            provider_name=provider_name,
            request_id=request_id,
            org_id=org_id,
            user_id=user_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            input_cost=input_cost,
            output_cost=output_cost,
            total_cost=total_cost,
            latency_ms=latency_ms,
            tokens_per_second=tokens_per_sec,
            quality_rating=quality_rating,
            error_occurred=0 if success else 1,
            error_message=error_message,
        )
        
        db.add(transaction)
        
        # Update provider monthly spend
        provider = await db.execute(
            select(ProviderCost).where(ProviderCost.provider_name == provider_name)
        )
        provider_row = provider.scalars().first()
        
        if provider_row:
            provider_row.monthly_spend += total_cost
            provider_row.monthly_tokens_used += total_tokens
            provider_row.total_spend_lifetime += total_cost
        
        await db.commit()
        
        return {
            "transaction_id": transaction.id,
            "provider": provider_name,
            "total_cost": float(total_cost),
            "tokens": total_tokens,
            "tokens_per_second": float(tokens_per_sec),
        }
    
    @staticmethod
    async def calculate_efficiency_score(
        db: AsyncSession,
        provider_name: str,
        days: int = 1,
    ) -> Dict[str, Any]:
        """Calculate daily efficiency score for a provider"""
        
        # Get transactions from last N days
        cutoff_date = datetime.now() - timedelta(days=days)
        
        query = select(ProviderCostTransaction).where(
            ProviderCostTransaction.provider_name == provider_name,
            ProviderCostTransaction.created_at >= cutoff_date,
        )
        
        result = await db.execute(query)
        transactions = result.scalars().all()
        
        if not transactions:
            return {"error": "No transactions found"}
        
        # Calculate metrics
        total_tokens = sum(t.total_tokens for t in transactions)
        total_cost = sum(float(t.total_cost) for t in transactions)
        avg_cost_per_token = total_cost / total_tokens if total_tokens > 0 else 0
        avg_latency = sum(t.latency_ms for t in transactions) / len(transactions)
        success_rate = (
            sum(1 for t in transactions if t.error_occurred == 0) / len(transactions) * 100
        )
        quality_ratings = [t.quality_rating for t in transactions if t.quality_rating]
        avg_quality = sum(quality_ratings) / len(quality_ratings) if quality_ratings else 0
        
        # Get baseline for comparison (current best provider)
        baseline_query = select(func.min(ProviderCostTransaction.total_cost) / func.max(ProviderCostTransaction.total_tokens)).where(
            ProviderCostTransaction.created_at >= cutoff_date,
        )
        baseline_result = await db.execute(baseline_query)
        baseline_cost = baseline_result.scalar() or avg_cost_per_token
        
        # Calculate component scores (0-100)
        # Cost: lower is better
        cost_score = min(100, max(0, (baseline_cost / avg_cost_per_token) * 100))
        
        # Speed: target ~200ms, lower is better
        speed_score = min(100, max(0, (200 / max(avg_latency, 1)) * 100))
        
        # Quality: 5 stars = 100, less = proportionally lower
        quality_score = (avg_quality / 5) * 100 if avg_quality > 0 else 50
        
        # Reliability: success rate directly
        reliability_score = success_rate
        
        # Weighted efficiency score
        efficiency_score = (
            cost_score * 0.3 +
            speed_score * 0.25 +
            quality_score * 0.25 +
            reliability_score * 0.2
        )
        
        return {
            "provider": provider_name,
            "date": datetime.now().date().isoformat(),
            "efficiency_score": round(efficiency_score, 2),
            "cost_efficiency_score": round(cost_score, 2),
            "speed_score": round(speed_score, 2),
            "quality_score": round(quality_score, 2),
            "reliability_score": round(reliability_score, 2),
            "metrics": {
                "avg_cost_per_token": round(avg_cost_per_token, 8),
                "avg_latency_ms": round(avg_latency, 0),
                "success_rate": round(success_rate, 2),
                "avg_quality_rating": round(avg_quality, 2),
                "request_count": len(transactions),
                "total_tokens": total_tokens,
                "total_cost": round(total_cost, 2),
            }
        }
    
    @staticmethod
    async def get_provider_rankings(
        db: AsyncSession,
        days: int = 1,
    ) -> List[Dict[str, Any]]:
        """Get all providers ranked by efficiency"""
        
        # Get all active providers
        query = select(ProviderCost).where(ProviderCost.is_enabled == 1)
        result = await db.execute(query)
        providers = result.scalars().all()
        
        rankings = []
        for provider in providers:
            score = await ProviderCostService.calculate_efficiency_score(
                db, provider.provider_name, days
            )
            if "error" not in score:
                rankings.append(score)
        
        # Sort by efficiency score descending
        rankings.sort(key=lambda x: x["efficiency_score"], reverse=True)
        
        return rankings
    
    @staticmethod
    async def get_monthly_cost_breakdown(
        db: AsyncSession,
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Get cost breakdown by provider for current month"""
        
        # Start of month
        now = datetime.now()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        
        query = select(
            ProviderCostTransaction.provider_name,
            func.sum(ProviderCostTransaction.total_cost).label("total_cost"),
            func.sum(ProviderCostTransaction.total_tokens).label("total_tokens"),
            func.count().label("request_count"),
        ).where(
            ProviderCostTransaction.created_at >= month_start,
        ).group_by(
            ProviderCostTransaction.provider_name,
        )
        
        if org_id:
            query = query.where(ProviderCostTransaction.org_id == org_id)
        
        result = await db.execute(query)
        rows = result.fetchall()
        
        breakdown = {
            "month": now.strftime("%Y-%m"),
            "providers": [],
            "total_cost": 0,
            "total_tokens": 0,
        }
        
        for row in rows:
            provider_cost = float(row.total_cost) if row.total_cost else 0
            breakdown["providers"].append({
                "provider": row.provider_name,
                "cost": round(provider_cost, 2),
                "tokens": row.total_tokens or 0,
                "requests": row.request_count or 0,
                "cost_per_token": round(provider_cost / max(row.total_tokens or 1, 1), 8),
            })
            breakdown["total_cost"] += provider_cost
            breakdown["total_tokens"] += row.total_tokens or 0
        
        # Sort by cost descending
        breakdown["providers"].sort(key=lambda x: x["cost"], reverse=True)
        
        return breakdown
    
    @staticmethod
    async def get_cheapest_provider_for_token_count(
        db: AsyncSession,
        token_count: int,
        require_latency_below_ms: Optional[int] = None,
        require_success_rate: Decimal = Decimal(99),
    ) -> Optional[str]:
        """
        Find cheapest provider capable of handling token count
        
        Considers:
        - Cost per token
        - Latency requirements
        - Success rate / reliability
        """
        
        query = select(ProviderCost).where(
            ProviderCost.is_enabled == 1,
            ProviderCost.max_tokens_per_request >= token_count,
            ProviderCost.success_rate >= require_success_rate,
        )
        
        if require_latency_below_ms:
            query = query.where(ProviderCost.avg_latency_ms <= require_latency_below_ms)
        
        result = await db.execute(query)
        providers = result.scalars().all()
        
        if not providers:
            return None
        
        # Calculate cost for this token count
        best_provider = None
        best_cost = float('inf')
        
        for provider in providers:
            estimated_cost = (
                Decimal(token_count) * 
                (provider.cost_per_1m_input_tokens + provider.cost_per_1m_output_tokens) / 
                Decimal(2_000_000)
            )
            
            if estimated_cost < best_cost:
                best_cost = estimated_cost
                best_provider = provider.provider_name
        
        return best_provider
