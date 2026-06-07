import hmac
import hashlib
import logging
from typing import Optional
from .schemas import GlobalRuntimeConfig

logger = logging.getLogger(__name__)

class ConfigGovernanceManager:
    """
    Manages typed validation, cryptographic signing, and approval workflows.
    """
    def __init__(self, signing_secret: bytes):
        self.signing_secret = signing_secret
        self.proposals = {}
        
    def create_proposal(self, proposal_id: str, payload: dict, author: str) -> GlobalRuntimeConfig:
        # Strictly validate against Pydantic schema
        config_obj = GlobalRuntimeConfig(**payload)
        self.proposals[proposal_id] = {
            "config": config_obj,
            "author": author,
            "status": "pending_review"
        }
        logger.info(f"Config proposal {proposal_id} created by {author}.")
        return config_obj
        
    def generate_diff(self, proposal_id: str, current_config: GlobalRuntimeConfig) -> dict:
        proposal = self.proposals.get(proposal_id)
        if not proposal:
            raise ValueError("Proposal not found")
            
        # Simplified dict diff logic
        current_dict = current_config.dict()
        proposed_dict = proposal["config"].dict()
        return {"current": current_dict, "proposed": proposed_dict}
        
    def approve_and_sign(self, proposal_id: str, approver: str) -> tuple[GlobalRuntimeConfig, str]:
        proposal = self.proposals.get(proposal_id)
        if not proposal:
            raise ValueError("Proposal not found")
            
        if proposal["author"] == approver:
            raise PermissionError("Author cannot approve their own config proposal (requires 2FA).")
            
        proposal["status"] = "approved"
        proposal["approver"] = approver
        
        config_obj: GlobalRuntimeConfig = proposal["config"]
        signature = self._sign_config(config_obj)
        
        logger.info(f"Config proposal {proposal_id} APPROVED by {approver}. Signature generated.")
        return config_obj, signature
        
    def verify_signature(self, config_obj: GlobalRuntimeConfig, signature: str) -> bool:
        expected = self._sign_config(config_obj)
        return hmac.compare_digest(expected, signature)
        
    def _sign_config(self, config_obj: GlobalRuntimeConfig) -> str:
        payload = config_obj.to_signed_payload().encode('utf-8')
        return hmac.new(self.signing_secret, payload, hashlib.sha256).hexdigest()
