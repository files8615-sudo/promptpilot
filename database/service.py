import logging
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value
from .models import PromptAnalysis, UserFeedback, User
from typing import Optional, List
from auth import verify_password, get_password_hash

logger = logging.getLogger(__name__)

class DatabaseService:
    def __init__(self, db: AsyncSession):
        self.db = db

    def _require_org_id(self, org_id: Optional[int] = None) -> Optional[int]:
        resolved = org_id
        if resolved is None:
            resolved = self.db.sync_session.info.get("current_org_id")
        return int(resolved) if resolved is not None else None

    # User Authentication Methods
    async def create_user(self, username: str, email: str, password: str) -> User:
        """Create a new user with hashed password and raw DEK."""
        hashed_password = get_password_hash(password)
        
        from services.tenant_crypto import generate_dek, encrypt_dek
        raw_key = generate_dek()
        enc_key = encrypt_dek(raw_key)

        user = User(
            username=username,
            email=email,
            hashed_password=hashed_password,
            encrypted_dek=enc_key
        )

        self.db.add(user)
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def get_user_by_username(self, username: str) -> Optional[User]:
        """Get user by username."""
        result = await self.db.execute(select(User).filter(User.username == username))
        return result.scalars().first()

    async def get_user_by_email(self, email: str) -> Optional[User]:
        """Get user by email."""
        result = await self.db.execute(select(User).filter(User.email == email))
        return result.scalars().first()

    async def authenticate_user(self, username: str, password: str) -> Optional[User]:
        """Authenticate user with username and password, with constant time response."""
        user = await self.get_user_by_username(username)
        if user:
            if verify_password(password, user.hashed_password):
                return user
        else:
            # Dummy hash to prevent timing attacks (user enumeration)
            # This is a valid bcrypt hash for "dummy" with work factor 12
            dummy_hash = "$2b$12$LiTbaTUOUrwC5fzckbi8I.SE63ZvkNcR20PUJBJQtfDEFosHbS7UO"
            try:
                verify_password(password, dummy_hash)
            except Exception:
                pass
        return None

    async def get_user_by_id(self, user_id: int) -> Optional[User]:
        """Get user by ID."""
        result = await self.db.execute(select(User).filter(User.id == user_id))
        return result.scalars().first()

    # Prompt Analysis Methods
    async def save_prompt_analysis(
        self,
        request_data: dict,
        result_data: dict,
        user_id: Optional[int] = None,
        tenant_key: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> PromptAnalysis:
        """Save a prompt analysis to the database, encrypting raw_prompt and best_prompt via GEE if user_id is set."""
        resolved_org_id = self._require_org_id(org_id)
        
        raw_prompt = request_data.get("raw_prompt", "")
        best_prompt = result_data.get("best_prompt", "")
        
        if user_id:
            user = await self.get_user_by_id(user_id)
            if user:
                from services.tenant_crypto import get_or_create_user_dek, encrypt_payload
                try:
                    user_dek = await get_or_create_user_dek(user, self.db)
                    raw_prompt = encrypt_payload(raw_prompt, user_dek)
                    best_prompt = encrypt_payload(best_prompt, user_dek)
                except Exception as exc:
                    logger.error("Failed to encrypt prompts during save: %s", exc)
                    
        analysis = PromptAnalysis(
            user_id=user_id,
            org_id=resolved_org_id,
            tenant_key=tenant_key or (f"org:{resolved_org_id}" if resolved_org_id is not None else None),
            raw_prompt=raw_prompt,
            audience=request_data.get("audience", ""),
            output_format=request_data.get("output_format", ""),
            tone=request_data.get("tone", ""),
            domain=request_data.get("domain", ""),
            chatbot_name=request_data.get("chatbot_name", "AI chatbot"),
            constraints=request_data.get("constraints", []),
            context_notes=request_data.get("context_notes", []),
            request_extras={
                k: request_data.get(k)
                for k in (
                    "competitive_context",
                    "channel_focus",
                    "budget_resources",
                    "differentiation",
                )
                if request_data.get(k)
            } or None,

            # Analysis results
            normalized_goal=result_data.get("analysis", {}).get("normalized_goal", ""),
            task_type=result_data.get("analysis", {}).get("task_type", ""),
            analysis_domain=result_data.get("analysis", {}).get("domain", ""),
            analysis_output_format=result_data.get("analysis", {}).get("output_format", ""),
            analysis_tone=result_data.get("analysis", {}).get("tone", ""),
            missing_fields=result_data.get("analysis", {}).get("missing_fields", []),
            risk_flags=result_data.get("analysis", {}).get("risk_flags", []),
            clarifying_questions=result_data.get("analysis", {}).get("clarifying_questions", []),
            quality_focus=result_data.get("analysis", {}).get("quality_focus", []),

            # Generated content
            best_prompt=best_prompt,
            variants=result_data.get("variants", []),
            scorecards=result_data.get("scorecards", []),

            # Optimization data
            optimization_data=result_data.get("optimization_data", {}),
            debugger_report=result_data.get("debugger_report", {}),
            cost_estimate=result_data.get("cost_estimate", {}),
            ab_test_data=result_data.get("ab_test", {}),
            model_provider=result_data.get("model_info", {}).get("provider", request_data.get("model_provider", "")),
            model_name=result_data.get("model_info", {}).get("model", request_data.get("model_name", "")),
            scoring_engine=result_data.get("scoring_engine", {}),
            ai_evaluation=result_data.get("ai_evaluation", {}),

            # Metadata
            execution_mode=result_data.get("execution_mode", ""),
            enable_optimization=request_data.get("enable_optimization", False)
        )

        self.db.add(analysis)
        await self.db.commit()
        await self.db.refresh(analysis)

        if user_id:
            user = await self.get_user_by_id(user_id)
            if user:
                from services.tenant_crypto import get_or_create_user_dek, decrypt_payload
                try:
                    user_dek = await get_or_create_user_dek(user, self.db)
                    set_committed_value(analysis, 'raw_prompt', decrypt_payload(analysis.raw_prompt, user_dek))
                    set_committed_value(analysis, 'best_prompt', decrypt_payload(analysis.best_prompt, user_dek))
                except Exception as exc:
                    logger.error("Failed to decrypt prompts during save return: %s", exc)

        return analysis

    async def get_prompt_analysis(self, analysis_id: int) -> Optional[PromptAnalysis]:
        """Retrieve a prompt analysis by ID and decrypt prompt payloads."""
        org_id = self._require_org_id()
        query = select(PromptAnalysis).filter(PromptAnalysis.id == analysis_id)
        if org_id is not None:
            query = query.filter(PromptAnalysis.org_id == org_id)
        result = await self.db.execute(query)
        analysis = result.scalars().first()
        if analysis and analysis.user_id:
            user = await self.get_user_by_id(analysis.user_id)
            if user:
                from services.tenant_crypto import get_or_create_user_dek, decrypt_payload
                try:
                    user_dek = await get_or_create_user_dek(user, self.db)
                    set_committed_value(analysis, 'raw_prompt', decrypt_payload(analysis.raw_prompt, user_dek))
                    set_committed_value(analysis, 'best_prompt', decrypt_payload(analysis.best_prompt, user_dek))
                except Exception:
                    set_committed_value(analysis, 'raw_prompt', "[ENCRYPTED_PII_UNREADABLE_OR_KEY_SHREDDED]")
                    set_committed_value(analysis, 'best_prompt', "[ENCRYPTED_PII_UNREADABLE_OR_KEY_SHREDDED]")
        return analysis

    async def get_user_analyses(
        self,
        user_id: int,
        limit: int = 20,
        tenant_key: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> List[PromptAnalysis]:
        """Get analyses for a specific user and decrypt prompt payloads."""
        resolved_org_id = self._require_org_id(org_id)
        query = select(PromptAnalysis).filter(PromptAnalysis.user_id == user_id)
        if resolved_org_id is not None:
            query = query.filter(PromptAnalysis.org_id == resolved_org_id)
        if tenant_key:
            query = query.filter(PromptAnalysis.tenant_key == tenant_key)
        query = query.order_by(PromptAnalysis.created_at.desc()).limit(limit)
        result = await self.db.execute(query)
        analyses = result.scalars().all()
        if analyses:
            user = await self.get_user_by_id(user_id)
            if user:
                from services.tenant_crypto import get_or_create_user_dek, decrypt_payload
                try:
                    user_dek = await get_or_create_user_dek(user, self.db)
                    for a in analyses:
                        set_committed_value(a, 'raw_prompt', decrypt_payload(a.raw_prompt, user_dek))
                        set_committed_value(a, 'best_prompt', decrypt_payload(a.best_prompt, user_dek))
                except Exception:
                    for a in analyses:
                        set_committed_value(a, 'raw_prompt', "[ENCRYPTED_PII_UNREADABLE_OR_KEY_SHREDDED]")
                        set_committed_value(a, 'best_prompt', "[ENCRYPTED_PII_UNREADABLE_OR_KEY_SHREDDED]")
        return analyses

    async def get_recent_analyses(
        self,
        limit: int = 10,
        tenant_key: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> List[PromptAnalysis]:
        """Get recent prompt analyses and decrypt prompt payloads dynamically."""
        resolved_org_id = self._require_org_id(org_id)
        query = select(PromptAnalysis)
        if resolved_org_id is not None:
            query = query.filter(PromptAnalysis.org_id == resolved_org_id)
        if tenant_key:
            query = query.filter(PromptAnalysis.tenant_key == tenant_key)
        query = query.order_by(PromptAnalysis.created_at.desc()).limit(limit)
        result = await self.db.execute(query)
        analyses = result.scalars().all()
        if analyses:
            user_deks = {}
            from services.tenant_crypto import get_or_create_user_dek, decrypt_payload
            from database.models import User

            # Batch fetch all unique users needed for DEK resolution in ONE query
            # instead of N sequential get_user_by_id() calls (N+1 bug fix).
            unique_user_ids = {a.user_id for a in analyses if a.user_id is not None}
            if unique_user_ids:
                user_batch_result = await self.db.execute(
                    select(User).where(User.id.in_(unique_user_ids))
                )
                users_by_id = {u.id: u for u in user_batch_result.scalars().all()}
                for uid, user in users_by_id.items():
                    try:
                        user_deks[uid] = await get_or_create_user_dek(user, self.db)
                    except Exception:
                        user_deks[uid] = None

            for a in analyses:
                if a.user_id:
                    dek = user_deks.get(a.user_id)
                    if dek:
                        set_committed_value(a, 'raw_prompt', decrypt_payload(a.raw_prompt, dek))
                        set_committed_value(a, 'best_prompt', decrypt_payload(a.best_prompt, dek))
                    else:
                        set_committed_value(a, 'raw_prompt', "[ENCRYPTED_PII_UNREADABLE_OR_KEY_SHREDDED]")
                        set_committed_value(a, 'best_prompt', "[ENCRYPTED_PII_UNREADABLE_OR_KEY_SHREDDED]")
        return analyses


    # Feedback Methods
    async def save_user_feedback(
        self,
        analysis_id: int,
        rating: int,
        feedback_text: str = "",
        suggestions: List[str] = None,
        user_id: Optional[int] = None,
        tenant_key: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> UserFeedback:
        """Save user feedback for a prompt analysis."""
        resolved_org_id = self._require_org_id(org_id)
        feedback = UserFeedback(
            user_id=user_id,
            org_id=resolved_org_id,
            tenant_key=tenant_key or (f"org:{resolved_org_id}" if resolved_org_id is not None else None),
            analysis_id=analysis_id,
            rating=rating,
            feedback_text=feedback_text,
            improvement_suggestions=suggestions or []
        )

        self.db.add(feedback)
        await self.db.commit()
        await self.db.refresh(feedback)
        return feedback

    async def get_feedback_stats(self, tenant_key: Optional[str] = None, org_id: Optional[int] = None) -> dict:
        """Get feedback statistics."""
        resolved_org_id = self._require_org_id(org_id)
        feedback_query = select(UserFeedback)
        if resolved_org_id is not None:
            feedback_query = feedback_query.filter(UserFeedback.org_id == resolved_org_id)
        if tenant_key:
            feedback_query = feedback_query.filter(UserFeedback.tenant_key == tenant_key)
            
        # For simplicity in async, we can just execute the count scalars manually
        # count query
        count_query = select(func.count()).select_from(feedback_query.subquery())
        total_feedback = (await self.db.execute(count_query)).scalar() or 0

        avg_query = select(func.avg(UserFeedback.rating))
        if resolved_org_id is not None:
            avg_query = avg_query.filter(UserFeedback.org_id == resolved_org_id)
        if tenant_key:
            avg_query = avg_query.filter(UserFeedback.tenant_key == tenant_key)
        avg_rating = (await self.db.execute(avg_query)).scalar() or 0

        rating_counts = {}
        for i in range(1, 6):
            q = select(func.count()).select_from(UserFeedback).filter(UserFeedback.rating == i)
            if resolved_org_id is not None:
                q = q.filter(UserFeedback.org_id == resolved_org_id)
            if tenant_key:
                q = q.filter(UserFeedback.tenant_key == tenant_key)
            rating_counts[i] = (await self.db.execute(q)).scalar() or 0

        return {
            "total_feedback": total_feedback,
            "average_rating": round(float(avg_rating), 2),
            "rating_distribution": rating_counts
        }

    async def get_user_feedback_stats(
        self,
        user_id: int,
        tenant_key: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> dict:
        """Get feedback statistics for a specific user."""
        resolved_org_id = self._require_org_id(org_id)
        user_feedback = select(func.count()).select_from(UserFeedback).filter(UserFeedback.user_id == user_id)
        if resolved_org_id is not None:
            user_feedback = user_feedback.filter(UserFeedback.org_id == resolved_org_id)
        if tenant_key:
            user_feedback = user_feedback.filter(UserFeedback.tenant_key == tenant_key)
        total_feedback = (await self.db.execute(user_feedback)).scalar() or 0
        
        avg_query = select(func.avg(UserFeedback.rating)).filter(UserFeedback.user_id == user_id)
        if resolved_org_id is not None:
            avg_query = avg_query.filter(UserFeedback.org_id == resolved_org_id)
        if tenant_key:
            avg_query = avg_query.filter(UserFeedback.tenant_key == tenant_key)
        avg_rating = (await self.db.execute(avg_query)).scalar() or 0

        return {
            "total_feedback": total_feedback,
            "average_rating": round(float(avg_rating), 2)
        }

    # Analytics Methods
    async def get_analytics_data(
        self,
        user_id: Optional[int] = None,
        tenant_key: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> dict:
        """Get comprehensive analytics data."""
        resolved_org_id = self._require_org_id(org_id)
        base_query = select(PromptAnalysis)
        feedback_query = select(UserFeedback)

        if user_id:
            base_query = base_query.filter(PromptAnalysis.user_id == user_id)
            feedback_query = feedback_query.filter(UserFeedback.user_id == user_id)
        if resolved_org_id is not None:
            base_query = base_query.filter(PromptAnalysis.org_id == resolved_org_id)
            feedback_query = feedback_query.filter(UserFeedback.org_id == resolved_org_id)
        if tenant_key:
            base_query = base_query.filter(PromptAnalysis.tenant_key == tenant_key)
            feedback_query = feedback_query.filter(UserFeedback.tenant_key == tenant_key)

        total_analyses = (await self.db.execute(select(func.count()).select_from(base_query.subquery()))).scalar() or 0
        total_feedback = (await self.db.execute(select(func.count()).select_from(feedback_query.subquery()))).scalar() or 0

        # Task type distribution (DB-side aggregation)
        grouped_query = select(
            func.coalesce(PromptAnalysis.task_type, "unknown"),
            func.count()
        )
        if user_id:
            grouped_query = grouped_query.filter(PromptAnalysis.user_id == user_id)
        if resolved_org_id is not None:
            grouped_query = grouped_query.filter(PromptAnalysis.org_id == resolved_org_id)
        if tenant_key:
            grouped_query = grouped_query.filter(PromptAnalysis.tenant_key == tenant_key)
        grouped_query = grouped_query.group_by(func.coalesce(PromptAnalysis.task_type, "unknown"))
        grouped_rows = await self.db.execute(grouped_query)
        task_types = {str(task_type): int(count) for task_type, count in grouped_rows.all()}

        # Average scores (scan scorecards only, avoid loading full ORM rows)
        avg_score = 0
        score_count = 0
        scorecards_query = select(PromptAnalysis.scorecards)
        if user_id:
            scorecards_query = scorecards_query.filter(PromptAnalysis.user_id == user_id)
        if resolved_org_id is not None:
            scorecards_query = scorecards_query.filter(PromptAnalysis.org_id == resolved_org_id)
        if tenant_key:
            scorecards_query = scorecards_query.filter(PromptAnalysis.tenant_key == tenant_key)
        scorecards_rows = await self.db.execute(scorecards_query)
        for (scorecards,) in scorecards_rows.all():
            if scorecards:
                for scorecard in scorecards:
                    if isinstance(scorecard, dict) and "total_score" in scorecard:
                        avg_score += scorecard["total_score"]
                        score_count += 1

        avg_score = avg_score / score_count if score_count > 0 else 0

        return {
            "total_analyses": total_analyses,
            "total_feedback": total_feedback,
            "task_type_distribution": task_types,
            "average_score": round(avg_score, 2),
            "score_count": score_count
        }

    async def delete_user_account(self, user_id: int) -> bool:
        """Hard delete user records and anonymize related UGC data for GDPR Right to be Forgotten."""
        user = await self.get_user_by_id(user_id)
        if not user:
            return False
            
        # Anonymize User Prompts
        await self.db.execute(
            PromptAnalysis.__table__.update().where(
                PromptAnalysis.user_id == user_id
            ).values(
                user_id=None,
                raw_prompt="[REDACTED PER GDPR ART. 17]",
                context_notes=[]
            )
        )
        
        # Anonymize Feedbacks
        await self.db.execute(
            UserFeedback.__table__.update().where(
                UserFeedback.user_id == user_id
            ).values(
                user_id=None,
                feedback_text="[REDACTED]"
            )
        )
        
        # Hard delete user
        await self.db.delete(user)
        await self.db.commit()
        return True
