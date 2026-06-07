import hashlib
import json
import logging
from typing import Any, Optional, Dict
from datetime import datetime
from dataclasses import asdict
from sqlalchemy.future import select
from database.models import PromptVersion, AsyncSessionLocal

logger = logging.getLogger(__name__)

class VersioningService:
    """
    Handles deterministic execution tracking, prompt versioning, and replay capability.
    """

    def generate_fingerprint(self, raw_prompt: str, config: Dict[str, Any]) -> str:
        """
        Creates a unique SHA-256 hash representing the exact input and configuration.
        """
        # Canonicalize config for stable hashing
        canonical_config = json.dumps(config, sort_keys=True)
        payload = f"{raw_prompt}||{canonical_config}"
        return hashlib.sha256(payload.encode()).hexdigest()

    async def save_version(
        self, 
        request: Any, 
        result: Any, 
        org_id: Optional[int] = None
    ) -> Optional[str]:
        """
        Saves a snapshot of the execution for audit and replay.
        """
        try:
            # Prepare config snapshot (everything except the raw prompt itself)
            config_dict = asdict(request)
            raw_prompt = config_dict.pop("raw_prompt", "")
            
            v_hash = self.generate_fingerprint(raw_prompt, config_dict)
            
            async with AsyncSessionLocal() as session:
                # Check if this version already exists (idempotency)
                existing = await session.execute(
                    select(PromptVersion).where(PromptVersion.version_hash == v_hash)
                )
                if existing.scalars().first():
                    logger.debug("VersioningService: Version %s already exists, skipping save.", v_hash[:8])
                    return v_hash

                new_version = PromptVersion(
                    version_hash=v_hash,
                    raw_prompt=raw_prompt,
                    config_snapshot=config_dict,
                    best_prompt=getattr(result, "best_prompt", ""),
                    result_snapshot=asdict(result),
                    model_name=getattr(request, "model_name", "unknown"),
                    provider=getattr(request, "model_provider", "unknown"),
                    latency_ms=result.timings.get("total_ms", 0) if hasattr(result, "timings") else 0,
                    total_tokens=result.cost_estimate.get("total_tokens", 0) if hasattr(result, "cost_estimate") else 0,
                    org_id=org_id
                )
                
                session.add(new_version)
                await session.commit()
                logger.info("VersioningService: Saved new prompt version %s", v_hash[:8])
                return v_hash
                
        except Exception as e:
            logger.error("VersioningService: Failed to save version: %s", e)
            return None

    async def get_version(self, version_hash: str, org_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """
        Retrieves a specific execution snapshot by its hash.
        """
        async with AsyncSessionLocal() as session:
            stmt = select(PromptVersion).where(PromptVersion.version_hash == version_hash)
            if org_id is not None:
                stmt = stmt.where(PromptVersion.org_id == org_id)
            result = await session.execute(stmt)
            version = result.scalars().first()
            if version:
                return {
                    "version_hash": version.version_hash,
                    "raw_prompt": version.raw_prompt,
                    "config": version.config_snapshot,
                    "best_prompt": version.best_prompt,
                    "result": version.result_snapshot,
                    "created_at": version.created_at.isoformat()
                }
        return None

    async def replay_version(self, version_hash: str, org_id: Optional[str] = None) -> Optional[Any]:
        """
        Re-executes a past version using its stored configuration.
        """
        version_data = await self.get_version(version_hash, org_id=org_id)
        if not version_data:
            logger.warning("VersioningService: Cannot replay, version %s not found", version_hash)
            return None
            
        from domain.models import PromptRequest
        from main import PromptSuggestionAgent
        
        # Reconstruct request
        config = version_data["config"]
        request = PromptRequest(
            raw_prompt=version_data["raw_prompt"],
            **config
        )
        
        # Re-run the agent (note: LLM outputs might still vary slightly unless seed is fixed)
        agent = PromptSuggestionAgent()
        logger.info("VersioningService: Replaying version %s", version_hash[:8])
        return await agent.run(request)

_versioning_service_shared = None

def get_versioning_service() -> VersioningService:
    global _versioning_service_shared
    if _versioning_service_shared is None:
        _versioning_service_shared = VersioningService()
    return _versioning_service_shared
