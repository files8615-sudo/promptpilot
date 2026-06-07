import logging
from typing import List, Dict, Any, Optional
from decimal import Decimal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import Column, String, Float, Integer, ForeignKey, DateTime, select, func, text
from sqlalchemy.orm import declarative_base

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Models for ORM Completeness ---
Base = declarative_base()

class OrgSpendTracking(Base):
    __tablename__ = "org_spend_tracking"
    id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False)
    org_id = Column(String, nullable=False)
    revenue = Column(Float, default=0.0)
    provider_cost = Column(Float, default=0.0)
    workload_type = Column(String, nullable=False)
    created_at = Column(DateTime, server_default=func.now())

class RoutingOutcomesDataset(Base):
    __tablename__ = "routing_outcomes_dataset"
    id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False)
    provider_name = Column(String, nullable=False)
    cache_hit = Column(Integer, default=0)
    cost = Column(Float, default=0.0)
    latency_ms = Column(Float, default=0.0)
    created_at = Column(DateTime, server_default=func.now())

class MarginEngine:
    """
    Economic Intelligence Layer for calculating profitability,
    detecting loss-leading workloads, and evaluating ROI.
    """
    def __init__(self, db_session: AsyncSession):
        self.db = db_session

    async def calculate_provider_margin_by_tenant(self, tenant_id: str) -> Dict[str, float]:
        """
        Calculates the margin for each provider for a specific tenant.
        Margin = Revenue from tenant - Cost from provider.
        """
        logger.info(f"Calculating provider margin for tenant: {tenant_id}")
        try:
            stmt = (
                select(
                    RoutingOutcomesDataset.provider_name,
                    func.sum(OrgSpendTracking.revenue).label("total_revenue"),
                    func.sum(RoutingOutcomesDataset.cost).label("total_cost")
                )
                .join(OrgSpendTracking, OrgSpendTracking.tenant_id == RoutingOutcomesDataset.tenant_id)
                .where(RoutingOutcomesDataset.tenant_id == tenant_id)
                .group_by(RoutingOutcomesDataset.provider_name)
            )
            
            result = await self.db.execute(stmt)
            rows = result.all()
            
            margins = {}
            for row in rows:
                provider = row.provider_name
                revenue = row.total_revenue or 0.0
                cost = row.total_cost or 0.0
                margins[provider] = revenue - cost
                
            return margins
        except Exception as e:
            logger.error(f"Failed to calculate provider margin for tenant {tenant_id}: {e}", exc_info=True)
            raise

    async def get_loss_leading_workloads(self, limit: int = 10) -> List[Dict[str, Any]]:
        """
        Detects workloads where the cost exceeds the revenue.
        """
        logger.info(f"Detecting loss-leading workloads (limit: {limit})")
        try:
            stmt = (
                select(
                    OrgSpendTracking.workload_type,
                    func.sum(OrgSpendTracking.revenue).label("total_revenue"),
                    func.sum(OrgSpendTracking.provider_cost).label("total_cost")
                )
                .group_by(OrgSpendTracking.workload_type)
                .having(func.sum(OrgSpendTracking.revenue) < func.sum(OrgSpendTracking.provider_cost))
                .order_by((func.sum(OrgSpendTracking.revenue) - func.sum(OrgSpendTracking.provider_cost)).asc())
                .limit(limit)
            )
            
            result = await self.db.execute(stmt)
            rows = result.all()
            
            loss_leaders = []
            for row in rows:
                revenue = row.total_revenue or 0.0
                cost = row.total_cost or 0.0
                loss_leaders.append({
                    "workload_type": row.workload_type,
                    "revenue": revenue,
                    "cost": cost,
                    "net_loss": cost - revenue
                })
            return loss_leaders
        except Exception as e:
            logger.error(f"Failed to fetch loss-leading workloads: {e}", exc_info=True)
            raise

    async def calculate_cache_roi(self) -> Dict[str, Any]:
        """
        Evaluates Return on Investment (ROI) of caching layer by estimating savings.
        """
        logger.info("Calculating Cache ROI")
        try:
            stmt = (
                select(
                    func.sum(RoutingOutcomesDataset.cost).label("cache_miss_cost"),
                    func.count(RoutingOutcomesDataset.id).label("total_requests"),
                    func.sum(RoutingOutcomesDataset.cache_hit).label("total_cache_hits")
                )
            )
            result = await self.db.execute(stmt)
            row = result.first()
            
            if not row or not row.total_requests:
                return {"roi_percentage": 0.0, "estimated_savings": 0.0}
            
            total_cache_hits = row.total_cache_hits or 0
            cache_miss_cost = row.cache_miss_cost or 0.0
            total_requests = row.total_requests or 1
            
            cache_miss_rate = (total_requests - total_cache_hits) / total_requests
            
            if cache_miss_rate > 0:
                average_cost_per_miss = cache_miss_cost / (total_requests - total_cache_hits)
            else:
                average_cost_per_miss = 0.0
                
            estimated_savings = average_cost_per_miss * total_cache_hits
            
            return {
                "total_requests": total_requests,
                "total_cache_hits": total_cache_hits,
                "estimated_savings": estimated_savings,
                "roi_percentage": (estimated_savings / (cache_miss_cost or 1.0)) * 100
            }
        except Exception as e:
            logger.error(f"Failed to calculate cache ROI: {e}", exc_info=True)
            raise

    async def calculate_org_profitability(self, org_id: str) -> Dict[str, float]:
        """
        Calculates gross profitability metrics for an organization.
        """
        logger.info(f"Calculating profitability for org: {org_id}")
        try:
            stmt = (
                select(
                    func.sum(OrgSpendTracking.revenue).label("total_revenue"),
                    func.sum(OrgSpendTracking.provider_cost).label("total_cost")
                )
                .where(OrgSpendTracking.org_id == org_id)
            )
            result = await self.db.execute(stmt)
            row = result.first()
            
            revenue = row.total_revenue or 0.0 if row else 0.0
            cost = row.total_cost or 0.0 if row else 0.0
            
            return {
                "org_id": org_id,
                "total_revenue": revenue,
                "total_cost": cost,
                "gross_profit": revenue - cost,
                "margin_percentage": ((revenue - cost) / revenue * 100) if revenue > 0 else 0.0
            }
        except Exception as e:
            logger.error(f"Failed to calculate org profitability for {org_id}: {e}", exc_info=True)
            raise
