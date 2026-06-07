import logging
import re
from datetime import datetime, timedelta, timezone
from typing import List, Pattern

from sqlalchemy import delete, select, update, Integer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import declarative_base
from sqlalchemy import Column, String, Boolean, DateTime, ForeignKey

# Setup logging
logger = logging.getLogger(__name__)

# --- Models Definitions ---
# These models represent the expected database schema for the multi-tenant AI platform.
# In a real application, these would be imported from a central models module.
Base = declarative_base()

class Tenant(Base):
    __tablename__ = "tenants"
    
    id = Column(String, primary_key=True)
    legal_hold = Column(Boolean, default=False, nullable=False)
    retention_days = Column(Integer, default=90, nullable=False)

class Prompt(Base):
    __tablename__ = "prompts"
    
    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, nullable=False, index=True)
    content = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)

class Trace(Base):
    __tablename__ = "traces"
    
    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String, nullable=False, index=True)
    trace_data = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)

class User(Base):
    __tablename__ = "users"
    
    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    email = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


# --- Lifecycle Manager ---

class LifecycleManager:
    """
    Manages data governance lifecycle including retention policies,
    PII redaction, and compliance with 'Right to be Forgotten' requests.
    """
    
    def __init__(self, session_factory):
        """
        Initialize the LifecycleManager.
        
        Args:
            session_factory: An async session factory (e.g., sessionmaker bound to AsyncEngine)
                             that yields sqlalchemy.ext.asyncio.AsyncSession
        """
        self.session_factory = session_factory

        # Pre-compile regex patterns for PII redaction to optimize performance.
        # This includes basic patterns for Emails, Phone Numbers, SSN, and Credit Cards.
        self.pii_patterns: List[tuple[Pattern[str], str]] = [
            # Email address
            (re.compile(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'), '[EMAIL_REDACTED]'),
            # Phone numbers (US format as an example: 123-456-7890 or (123) 456-7890)
            (re.compile(r'\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}'), '[PHONE_REDACTED]'),
            # Social Security Number (SSN)
            (re.compile(r'\b\d{3}-\d{2}-\d{4}\b'), '[SSN_REDACTED]'),
            # Credit Card Numbers (13 to 19 digits)
            (re.compile(r'\b(?:\d[ -]*?){13,19}\b'), '[CC_REDACTED]'),
        ]

    async def enforce_retention_policies(self) -> None:
        """
        A scheduled task method that deletes old traces and prompts based on tenant-specific
        retention policies, explicitly bypassing tenants currently on legal hold.
        """
        logger.info("Starting enforcement of data retention policies.")
        
        try:
            async with self.session_factory() as session:
                # Find all tenants not on legal hold
                tenants_query = select(Tenant).where(Tenant.legal_hold == False)
                result = await session.execute(tenants_query)
                tenants = result.scalars().all()
                
                if not tenants:
                    logger.info("No tenants found requiring retention policy enforcement.")
                    return

                total_prompts_deleted = 0
                total_traces_deleted = 0

                for tenant in tenants:
                    if not tenant.retention_days or tenant.retention_days <= 0:
                        logger.debug(f"Tenant {tenant.id} has no retention policy set or it is invalid. Skipping.")
                        continue
                        
                    cutoff_date = datetime.now(timezone.utc) - timedelta(days=tenant.retention_days)
                    
                    try:
                        # Delete old prompts for this tenant
                        delete_prompts = delete(Prompt).where(
                            Prompt.tenant_id == tenant.id,
                            Prompt.created_at < cutoff_date
                        )
                        prompts_result = await session.execute(delete_prompts)
                        prompts_deleted = prompts_result.rowcount
                        
                        # Delete old traces for this tenant
                        delete_traces = delete(Trace).where(
                            Trace.tenant_id == tenant.id,
                            Trace.created_at < cutoff_date
                        )
                        traces_result = await session.execute(delete_traces)
                        traces_deleted = traces_result.rowcount
                        
                        await session.commit()
                        
                        total_prompts_deleted += prompts_deleted
                        total_traces_deleted += traces_deleted
                        
                        logger.info(f"Tenant {tenant.id} retention applied: Deleted {prompts_deleted} prompts, {traces_deleted} traces older than {cutoff_date}.")
                        
                    except SQLAlchemyError as e:
                        await session.rollback()
                        logger.error(f"Database error while enforcing retention for tenant {tenant.id}: {str(e)}", exc_info=True)
                        # Continue with the next tenant even if one fails
                        
                logger.info(f"Completed retention policy enforcement. Total deleted: {total_prompts_deleted} prompts, {total_traces_deleted} traces.")
                
        except Exception as e:
            logger.error(f"Unexpected error during retention policy enforcement: {str(e)}", exc_info=True)

    async def redact_pii(self, text: str) -> str:
        """
        Redacts Personally Identifiable Information (PII) from the given text using regex heuristics.
        
        Args:
            text (str): The raw text (e.g., prompt content) to redact.
            
        Returns:
            str: The text with detected PII replaced by placeholder strings.
        """
        if not text:
            return text
            
        redacted_text = text
        for pattern, replacement in self.pii_patterns:
            try:
                redacted_text = pattern.sub(replacement, redacted_text)
            except Exception as e:
                logger.warning(f"Error applying PII regex pattern {pattern}: {str(e)}")
                
        return redacted_text

    async def execute_right_to_be_forgotten(self, tenant_id: str, user_id: str) -> None:
        """
        Executes a 'Right to be Forgotten' request by performing a cascading hard delete
        across all relevant Postgres tables for a specific user within a tenant.
        
        Args:
            tenant_id (str): The identifier of the tenant.
            user_id (str): The identifier of the user requesting deletion.
        """
        logger.info(f"Executing Right to be Forgotten for user {user_id} in tenant {tenant_id}.")
        
        try:
            async with self.session_factory() as session:
                # We do this within a single transaction to ensure atomicity
                async with session.begin():
                    # Delete Prompts
                    prompts_stmt = delete(Prompt).where(
                        Prompt.tenant_id == tenant_id,
                        Prompt.user_id == user_id
                    )
                    prompts_result = await session.execute(prompts_stmt)
                    
                    # Delete Traces
                    traces_stmt = delete(Trace).where(
                        Trace.tenant_id == tenant_id,
                        Trace.user_id == user_id
                    )
                    traces_result = await session.execute(traces_stmt)
                    
                    # Delete User Record itself
                    users_stmt = delete(User).where(
                        User.tenant_id == tenant_id,
                        User.id == user_id
                    )
                    users_result = await session.execute(users_stmt)
                    
                    logger.info(
                        f"Right to be Forgotten completed for user {user_id} in tenant {tenant_id}. "
                        f"Deleted {users_result.rowcount} user records, {prompts_result.rowcount} prompts, "
                        f"and {traces_result.rowcount} traces."
                    )
                    
        except SQLAlchemyError as e:
            logger.error(f"Database error during Right to be Forgotten for user {user_id}: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error during Right to be Forgotten for user {user_id}: {str(e)}", exc_info=True)
            raise

    async def set_legal_hold(self, tenant_id: str, hold: bool) -> None:
        """
        Flags a tenant to bypass retention deletion by setting a legal hold.
        
        Args:
            tenant_id (str): The identifier of the tenant.
            hold (bool): True to enable legal hold, False to disable.
        """
        logger.info(f"Setting legal hold for tenant {tenant_id} to {hold}.")
        
        try:
            async with self.session_factory() as session:
                async with session.begin():
                    stmt = update(Tenant).where(Tenant.id == tenant_id).values(legal_hold=hold)
                    result = await session.execute(stmt)
                    
                    if result.rowcount == 0:
                        logger.warning(f"Tenant {tenant_id} not found when trying to set legal hold.")
                    else:
                        logger.info(f"Successfully updated legal hold status for tenant {tenant_id}.")
                        
        except SQLAlchemyError as e:
            logger.error(f"Database error while setting legal hold for tenant {tenant_id}: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error while setting legal hold for tenant {tenant_id}: {str(e)}", exc_info=True)
            raise
