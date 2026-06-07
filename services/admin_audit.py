from datetime import datetime
from typing import Optional, List, Dict, Any
from sqlalchemy import (
    Column, String, Integer, DateTime, Text, JSON, 
    BigInteger, Index, func, select
)
from sqlalchemy.ext.asyncio import AsyncSession
from database.models import Base


class AdminAuditLog(Base):
    """Administrative action audit log for compliance and forensics"""
    
    __tablename__ = "admin_audit_logs"
    
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    
    # Actor information
    admin_user_id = Column(String(255), nullable=False, index=True)
    admin_email = Column(String(255), nullable=False)
    admin_role = Column(String(100), nullable=False)  # super_admin, billing_admin, ops_admin
    
    # Action information
    action_type = Column(String(100), nullable=False, index=True)  # CREATE, UPDATE, DELETE, EXPORT, SUSPEND, etc
    resource_type = Column(String(100), nullable=False, index=True)  # User, Organization, Invoice, etc
    resource_id = Column(String(255), nullable=True, index=True)
    resource_name = Column(String(500), nullable=True)
    
    # Change details
    before_state = Column(JSON, nullable=True)  # Previous values
    after_state = Column(JSON, nullable=True)   # New values
    changed_fields = Column(JSON, nullable=True)  # List of fields changed
    
    # Request context
    request_ip = Column(String(45), nullable=False)  # IPv4 or IPv6
    request_user_agent = Column(Text, nullable=True)
    request_path = Column(String(500), nullable=True)
    request_method = Column(String(10), nullable=True)  # GET, POST, PUT, DELETE
    
    # Result
    status_code = Column(Integer, nullable=False)  # 200, 400, 403, 500, etc
    success = Column(Integer, default=1, nullable=False)  # 1=success, 0=failure
    error_message = Column(Text, nullable=True)
    
    # Timeline
    duration_ms = Column(Integer, nullable=False)  # Query execution time
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    
    # Compliance
    requires_approval = Column(Integer, default=0, nullable=False)  # High-risk actions need approval
    approval_status = Column(String(50), nullable=True)  # pending, approved, rejected
    approval_by_user_id = Column(String(255), nullable=True)
    approval_timestamp = Column(DateTime(timezone=True), nullable=True)
    
    # Indexes for common queries
    __table_args__ = (
        Index('ix_audit_admin_action_time', 'admin_user_id', 'action_type', 'created_at'),
        Index('ix_audit_resource_time', 'resource_type', 'resource_id', 'created_at'),
        Index('ix_audit_risk_level', 'action_type', 'success', 'created_at'),
    )


class AuditExportLog(Base):
    """Track all data exports for compliance"""
    
    __tablename__ = "audit_export_logs"
    
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    
    admin_user_id = Column(String(255), nullable=False)
    admin_email = Column(String(255), nullable=False)
    
    export_type = Column(String(100), nullable=False)  # invoices, users, transactions, etc
    filter_criteria = Column(JSON, nullable=True)  # What was filtered
    record_count = Column(Integer, nullable=False)
    
    file_path = Column(String(500), nullable=True)
    file_hash = Column(String(64), nullable=True)  # SHA256 of exported file
    
    request_ip = Column(String(45), nullable=False)
    request_user_agent = Column(Text, nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    
    __table_args__ = (
        Index('ix_export_admin_time', 'admin_user_id', 'created_at'),
        Index('ix_export_type_time', 'export_type', 'created_at'),
    )


class AccessLog(Base):
    """Track all admin panel access"""
    
    __tablename__ = "admin_access_logs"
    
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    
    admin_user_id = Column(String(255), nullable=False, index=True)
    admin_email = Column(String(255), nullable=False)
    
    login_time = Column(DateTime(timezone=True), nullable=False)
    logout_time = Column(DateTime(timezone=True), nullable=True)
    
    request_ip = Column(String(45), nullable=False)
    location = Column(String(255), nullable=True)  # Geo IP
    
    session_id = Column(String(255), nullable=False, index=True)
    session_duration_sec = Column(Integer, nullable=True)
    
    authentication_method = Column(String(50), nullable=False)  # password, mfa, sso, etc
    mfa_verified = Column(Integer, default=0)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    
    __table_args__ = (
        Index('ix_access_admin_time', 'admin_user_id', 'created_at'),
        Index('ix_access_ip_time', 'request_ip', 'created_at'),
    )


class SensitiveDataAccessLog(Base):
    """Track access to sensitive data (PII, payment info, etc)"""
    
    __tablename__ = "sensitive_data_access_logs"
    
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    
    admin_user_id = Column(String(255), nullable=False, index=True)
    admin_email = Column(String(255), nullable=False)
    
    data_type = Column(String(100), nullable=False)  # payment_method, ssn, api_key, etc
    resource_type = Column(String(100), nullable=False)  # User, Organization, etc
    resource_id = Column(String(255), nullable=False)
    
    access_reason = Column(String(500), nullable=True)  # Why was this accessed?
    access_method = Column(String(100), nullable=False)  # API call, direct query, export, etc
    
    data_sample = Column(String(255), nullable=True)  # First/last 4 digits, masked value
    
    request_ip = Column(String(45), nullable=False)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    
    __table_args__ = (
        Index('ix_sensitive_admin_time', 'admin_user_id', 'created_at'),
        Index('ix_sensitive_resource', 'resource_type', 'resource_id', 'created_at'),
        Index('ix_sensitive_datatype', 'data_type', 'created_at'),
    )


class FailedAuthAttempt(Base):
    """Track failed authentication attempts for security"""
    
    __tablename__ = "admin_failed_auth_attempts"
    
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    
    admin_email = Column(String(255), nullable=False, index=True)
    
    attempt_type = Column(String(50), nullable=False)  # password, mfa, api_key, etc
    failure_reason = Column(String(255), nullable=False)
    
    request_ip = Column(String(45), nullable=False, index=True)
    request_user_agent = Column(Text, nullable=True)
    
    attempt_count = Column(Integer, default=1)  # Cumulative for this IP/email
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    
    __table_args__ = (
        Index('ix_failed_auth_recent', 'admin_email', 'created_at'),
        Index('ix_failed_auth_ip', 'request_ip', 'created_at'),
    )


class AdminAuditService:
    """Service for logging and querying admin audit trails"""
    
    @staticmethod
    async def log_action(
        db: AsyncSession,
        admin_user_id: str,
        admin_email: str,
        admin_role: str,
        action_type: str,
        resource_type: str,
        resource_id: Optional[str],
        resource_name: Optional[str],
        before_state: Optional[Dict[str, Any]],
        after_state: Optional[Dict[str, Any]],
        request_ip: str,
        request_method: str,
        request_path: str,
        status_code: int,
        duration_ms: int,
        success: bool = True,
        error_message: Optional[str] = None,
        request_user_agent: Optional[str] = None,
        requires_approval: bool = False,
    ) -> int:
        """Log an admin action"""
        
        changed_fields = None
        if before_state and after_state:
            changed_fields = [
                field for field in after_state 
                if before_state.get(field) != after_state.get(field)
            ]
        
        log = AdminAuditLog(
            admin_user_id=admin_user_id,
            admin_email=admin_email,
            admin_role=admin_role,
            action_type=action_type,
            resource_type=resource_type,
            resource_id=resource_id,
            resource_name=resource_name,
            before_state=before_state,
            after_state=after_state,
            changed_fields=changed_fields,
            request_ip=request_ip,
            request_method=request_method,
            request_path=request_path,
            request_user_agent=request_user_agent,
            status_code=status_code,
            success=1 if success else 0,
            error_message=error_message,
            duration_ms=duration_ms,
            requires_approval=1 if requires_approval else 0,
        )
        
        db.add(log)
        await db.commit()
        return log.id
    
    @staticmethod
    async def log_data_access(
        db: AsyncSession,
        admin_user_id: str,
        admin_email: str,
        data_type: str,
        resource_type: str,
        resource_id: str,
        access_reason: Optional[str],
        access_method: str,
        data_sample: Optional[str],
        request_ip: str,
    ) -> None:
        """Log sensitive data access"""
        
        log = SensitiveDataAccessLog(
            admin_user_id=admin_user_id,
            admin_email=admin_email,
            data_type=data_type,
            resource_type=resource_type,
            resource_id=resource_id,
            access_reason=access_reason,
            access_method=access_method,
            data_sample=data_sample,
            request_ip=request_ip,
        )
        
        db.add(log)
        await db.commit()
    
    @staticmethod
    async def get_audit_trail(
        db: AsyncSession,
        admin_user_id: Optional[str] = None,
        resource_type: Optional[str] = None,
        resource_id: Optional[str] = None,
        action_type: Optional[str] = None,
        days: int = 30,
        limit: int = 1000,
    ) -> List[Dict]:
        """Query audit logs"""
        
        query = select(AdminAuditLog).where(
            AdminAuditLog.created_at >= datetime.now().replace(day=1)
        )
        
        if admin_user_id:
            query = query.where(AdminAuditLog.admin_user_id == admin_user_id)
        if resource_type:
            query = query.where(AdminAuditLog.resource_type == resource_type)
        if resource_id:
            query = query.where(AdminAuditLog.resource_id == resource_id)
        if action_type:
            query = query.where(AdminAuditLog.action_type == action_type)
        
        query = query.order_by(AdminAuditLog.created_at.desc()).limit(limit)
        
        result = await db.execute(query)
        return [dict(row) for row in result.scalars()]
    
    @staticmethod
    async def check_failed_auth_threshold(
        db: AsyncSession,
        admin_email: str,
        request_ip: str,
        threshold: int = 5,
        window_minutes: int = 30,
    ) -> bool:
        """Check if IP/email has exceeded failed auth attempts"""
        
        query = select(func.count()).select_from(FailedAuthAttempt).where(
            FailedAuthAttempt.admin_email == admin_email,
            FailedAuthAttempt.request_ip == request_ip,
            FailedAuthAttempt.created_at >= datetime.now().replace(
                minute=datetime.now().minute - window_minutes
            ),
        )
        
        result = await db.execute(query)
        count = result.scalar() or 0
        
        return count >= threshold
