from datetime import datetime, timedelta
from typing import Optional, Dict, List, Any
from sqlalchemy import Column, String, DateTime, Numeric, Integer, JSON, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase


class EnterpriseOrganization(DeclarativeBase):
    """Enterprise customer organization"""
    
    __tablename__ = "enterprise_organizations"
    
    id = Column(String(255), primary_key=True)
    name = Column(String(500), nullable=False, index=True)
    industry = Column(String(100), nullable=True)
    
    # Admin settings
    admin_email = Column(String(255), nullable=False)
    support_contact_email = Column(String(255), nullable=True)
    
    # Billing tier
    billing_tier = Column(String(50), default='enterprise', nullable=False)  # startup, growth, enterprise
    annual_commit = Column(Numeric(12, 2), nullable=True)  # Annual commitment in INR
    monthly_usage_limit = Column(Integer, nullable=True)  # Max tokens/month
    
    # Overages
    overage_price_per_1k_tokens = Column(Numeric(10, 4), default=40, nullable=False)  # INR per 1000 tokens
    
    # Feature toggles
    enable_api_keys = Column(Integer, default=1, nullable=False)
    enable_webhooks = Column(Integer, default=1, nullable=False)
    enable_sso = Column(Integer, default=1, nullable=False)
    enable_audit_logs = Column(Integer, default=1, nullable=False)
    enable_custom_models = Column(Integer, default=0, nullable=False)
    
    # Usage tracking
    current_month_usage = Column(Integer, default=0, nullable=False)
    month_start_date = Column(DateTime(timezone=True), nullable=True)
    
    # Status
    is_active = Column(Integer, default=1, nullable=False)
    is_suspended = Column(Integer, default=0, nullable=False)  # Suspended for non-payment
    suspension_reason = Column(String(255), nullable=True)
    
    metadata = Column(JSON, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AdminUser(DeclarativeBase):
    """Admin user accounts for enterprise dashboard"""
    
    __tablename__ = "admin_users"
    
    id = Column(String(255), primary_key=True)
    
    # Organization
    org_id = Column(String(255), nullable=False, index=True)
    
    # User info
    email = Column(String(255), nullable=False, unique=True)
    full_name = Column(String(255), nullable=False)
    
    # Access control
    role = Column(String(50), default='member', nullable=False)  # owner, admin, billing_admin, member
    permissions = Column(JSON, nullable=True)  # Override default permissions
    
    # MFA
    mfa_enabled = Column(Integer, default=1, nullable=False)
    mfa_secret = Column(String(255), nullable=True)
    
    # Status
    is_active = Column(Integer, default=1, nullable=False)
    last_login_at = Column(DateTime(timezone=True), nullable=True)
    password_reset_required = Column(Integer, default=0, nullable=False)
    
    # API key for programmatic access
    api_key = Column(String(255), nullable=True, unique=True)
    api_key_created_at = Column(DateTime(timezone=True), nullable=True)
    api_key_last_used_at = Column(DateTime(timezone=True), nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class DashboardWidget(DeclarativeBase):
    """Customizable dashboard widgets for admins"""
    
    __tablename__ = "dashboard_widgets"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    org_id = Column(String(255), nullable=False, index=True)
    admin_id = Column(String(255), nullable=False)
    
    widget_type = Column(String(100), nullable=False)  # usage_meter, cost_breakdown, alerts, etc
    position = Column(Integer, nullable=False)  # Order on dashboard
    
    config = Column(JSON, nullable=False)  # Widget-specific config
    is_visible = Column(Integer, default=1, nullable=False)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class EnterpriseAlert(DeclarativeBase):
    """Alerts for enterprise admins (high costs, failures, etc)"""
    
    __tablename__ = "enterprise_alerts"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    
    org_id = Column(String(255), nullable=False, index=True)
    
    alert_type = Column(String(100), nullable=False)  # usage_limit, cost_spike, api_failure, etc
    severity = Column(String(20), nullable=False)  # info, warning, critical
    
    title = Column(String(255), nullable=False)
    description = Column(String(1000), nullable=True)
    
    # Alert data
    metric_name = Column(String(100), nullable=True)
    threshold_value = Column(Numeric(12, 2), nullable=True)
    current_value = Column(Numeric(12, 2), nullable=True)
    
    # Status
    is_resolved = Column(Integer, default=0, nullable=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    
    # Recipient
    notify_admins = Column(Integer, default=1, nullable=False)
    notify_email = Column(String(255), nullable=True)
    email_sent_at = Column(DateTime(timezone=True), nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class AdminDashboardService:
    """Service for enterprise admin dashboard operations"""
    
    @staticmethod
    async def get_organization_overview(
        db: AsyncSession,
        org_id: str,
    ) -> Dict[str, Any]:
        """Get comprehensive org overview for dashboard"""
        
        # Get org
        org_query = select(EnterpriseOrganization).where(
            EnterpriseOrganization.id == org_id
        )
        org_result = await db.execute(org_query)
        org = org_result.scalars().first()
        
        if not org:
            return {}
        
        # Get current month metrics
        from services.provider_cost_intelligence import ProviderCostTransaction
        
        month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        
        cost_query = select(
            func.sum(ProviderCostTransaction.total_cost),
            func.sum(ProviderCostTransaction.total_tokens),
            func.count(),
        ).where(
            ProviderCostTransaction.org_id == org_id,
            ProviderCostTransaction.created_at >= month_start,
        )
        
        cost_result = await db.execute(cost_query)
        total_cost, total_tokens, request_count = cost_result.first()
        
        # Calculate overage
        overage_tokens = max(0, (total_tokens or 0) - (org.monthly_usage_limit or 0))
        overage_cost = Decimal(overage_tokens) * Decimal(org.overage_price_per_1k_tokens) / 1000
        
        return {
            "org_id": org.id,
            "name": org.name,
            "billing_tier": org.billing_tier,
            "is_active": org.is_active == 1,
            "is_suspended": org.is_suspended == 1,
            "current_month": {
                "tokens_used": total_tokens or 0,
                "cost_inr": float(total_cost) if total_cost else 0,
                "requests": request_count or 0,
                "usage_limit": org.monthly_usage_limit,
                "overage_tokens": overage_tokens,
                "overage_cost": float(overage_cost),
            },
            "limits": {
                "monthly_tokens": org.monthly_usage_limit,
                "overage_price_per_1k": float(org.overage_price_per_1k_tokens),
                "annual_commit": float(org.annual_commit) if org.annual_commit else None,
            }
        }
    
    @staticmethod
    async def get_admin_users(
        db: AsyncSession,
        org_id: str,
    ) -> List[Dict[str, Any]]:
        """Get all admin users for organization"""
        
        query = select(AdminUser).where(
            AdminUser.org_id == org_id,
            AdminUser.is_active == 1,
        ).order_by(AdminUser.created_at)
        
        result = await db.execute(query)
        users = result.scalars().all()
        
        return [
            {
                "id": u.id,
                "email": u.email,
                "name": u.full_name,
                "role": u.role,
                "mfa_enabled": u.mfa_enabled == 1,
                "last_login": u.last_login_at.isoformat() if u.last_login_at else None,
            }
            for u in users
        ]
    
    @staticmethod
    async def create_admin_user(
        db: AsyncSession,
        org_id: str,
        email: str,
        full_name: str,
        role: str = "member",
    ) -> Dict[str, Any]:
        """Invite new admin user"""
        
        user_id = f"admin_{org_id}_{email.split('@')[0]}_{datetime.now().timestamp()}"
        
        user = AdminUser(
            id=user_id,
            org_id=org_id,
            email=email,
            full_name=full_name,
            role=role,
            mfa_enabled=1,
        )
        
        db.add(user)
        await db.commit()
        
        # TODO: Send invitation email
        
        return {
            "id": user.id,
            "email": user.email,
            "role": user.role,
            "invitation_sent": True,
        }
    
    @staticmethod
    async def get_alerts(
        db: AsyncSession,
        org_id: str,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Get active alerts for organization"""
        
        query = select(EnterpriseAlert).where(
            EnterpriseAlert.org_id == org_id,
            EnterpriseAlert.is_resolved == 0,
        ).order_by(
            EnterpriseAlert.created_at.desc()
        ).limit(limit)
        
        result = await db.execute(query)
        alerts = result.scalars().all()
        
        return [
            {
                "id": a.id,
                "type": a.alert_type,
                "severity": a.severity,
                "title": a.title,
                "description": a.description,
                "metric_name": a.metric_name,
                "threshold": float(a.threshold_value) if a.threshold_value else None,
                "current_value": float(a.current_value) if a.current_value else None,
                "created_at": a.created_at.isoformat(),
            }
            for a in alerts
        ]
    
    @staticmethod
    async def create_alert(
        db: AsyncSession,
        org_id: str,
        alert_type: str,
        severity: str,
        title: str,
        description: Optional[str] = None,
        metric_name: Optional[str] = None,
        threshold_value: Optional[float] = None,
        current_value: Optional[float] = None,
    ) -> int:
        """Create new alert"""
        
        alert = EnterpriseAlert(
            org_id=org_id,
            alert_type=alert_type,
            severity=severity,
            title=title,
            description=description,
            metric_name=metric_name,
            threshold_value=threshold_value,
            current_value=current_value,
        )
        
        db.add(alert)
        await db.commit()
        
        return alert.id
    
    @staticmethod
    async def get_usage_trends(
        db: AsyncSession,
        org_id: str,
        days: int = 30,
    ) -> Dict[str, List]:
        """Get usage trend data for charts"""
        
        from services.provider_cost_intelligence import ProviderCostTransaction
        
        cutoff_date = datetime.now() - timedelta(days=days)
        
        query = select(
            func.date(ProviderCostTransaction.created_at).label('date'),
            func.sum(ProviderCostTransaction.total_tokens).label('tokens'),
            func.sum(ProviderCostTransaction.total_cost).label('cost'),
            func.count().label('requests'),
        ).where(
            ProviderCostTransaction.org_id == org_id,
            ProviderCostTransaction.created_at >= cutoff_date,
        ).group_by(
            func.date(ProviderCostTransaction.created_at)
        ).order_by(
            func.date(ProviderCostTransaction.created_at)
        )
        
        result = await db.execute(query)
        rows = result.fetchall()
        
        return {
            "dates": [row.date.isoformat() for row in rows],
            "tokens": [row.tokens for row in rows],
            "costs": [float(row.cost) for row in rows],
            "requests": [row.requests for row in rows],
        }
    
    @staticmethod
    async def update_usage_limit(
        db: AsyncSession,
        org_id: str,
        monthly_limit: int,
    ) -> None:
        """Update organization's monthly usage limit"""
        
        org = await db.get(EnterpriseOrganization, org_id)
        if org:
            org.monthly_usage_limit = monthly_limit
            await db.commit()
    
    @staticmethod
    async def suspend_organization(
        db: AsyncSession,
        org_id: str,
        reason: str,
    ) -> None:
        """Suspend organization access"""
        
        org = await db.get(EnterpriseOrganization, org_id)
        if org:
            org.is_suspended = 1
            org.suspension_reason = reason
            await db.commit()
            
            # TODO: Notify admin, revoke API keys, etc
    
    @staticmethod
    async def export_organization_data(
        db: AsyncSession,
        org_id: str,
        export_types: List[str],  # ['billing', 'users', 'api_keys', 'audit_logs']
    ) -> Dict[str, Any]:
        """Export organization data for compliance"""
        
        export_data = {
            "org_id": org_id,
            "exported_at": datetime.now().isoformat(),
            "export_types": export_types,
        }
        
        if "billing" in export_types:
            from services.provider_cost_intelligence import ProviderCostTransaction
            
            query = select(ProviderCostTransaction).where(
                ProviderCostTransaction.org_id == org_id,
            ).order_by(ProviderCostTransaction.created_at.desc())
            
            result = await db.execute(query)
            transactions = result.scalars().all()
            
            export_data["billing"] = [
                {
                    "date": t.created_at.isoformat(),
                    "provider": t.provider_name,
                    "tokens": t.total_tokens,
                    "cost": float(t.total_cost),
                }
                for t in transactions
            ]
        
        if "users" in export_types:
            export_data["users"] = await AdminDashboardService.get_admin_users(db, org_id)
        
        if "audit_logs" in export_types:
            from services.admin_audit import AdminAuditLog
            
            query = select(AdminAuditLog).where(
                AdminAuditLog.resource_id == org_id,
            ).order_by(AdminAuditLog.created_at.desc()).limit(1000)
            
            result = await db.execute(query)
            logs = result.scalars().all()
            
            export_data["audit_logs"] = [
                {
                    "date": l.created_at.isoformat(),
                    "admin": l.admin_email,
                    "action": l.action_type,
                    "resource": l.resource_type,
                    "status": "success" if l.success else "failed",
                }
                for l in logs
            ]
        
        return export_data
