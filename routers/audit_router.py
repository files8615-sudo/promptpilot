from fastapi import APIRouter, Depends, HTTPException, Query, Header
from typing import Dict, Any
from datetime import datetime, timedelta, timezone
import uuid
import logging

from services.audit.evidence_collector import EvidenceCollector
from services.audit.soc2_bundle import SOC2BundleGenerator
from services.audit.iso27001_bundle import ISO27001BundleGenerator
from services.audit.hipaa_bundle import HIPAABundleGenerator
from services.audit.gdpr_bundle import GDPRBundleGenerator

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/audit", tags=["audit"])

# In-memory store for async audit jobs (for demonstration/Phase 4 logic)
_jobs_store = {}

def verify_admin(x_admin_api_key: str = Header(None, alias="X-Admin-API-Key")):
    import os
    import secrets
    expected = os.getenv("ADMIN_API_KEY")
    if not expected or expected == "dev_admin_key" or not x_admin_api_key:
        raise HTTPException(status_code=403, detail="Unauthorized admin access")
    if not secrets.compare_digest(x_admin_api_key, expected):
        raise HTTPException(status_code=403, detail="Unauthorized admin access")

@router.post("/generate/{framework}", dependencies=[Depends(verify_admin)])
async def generate_audit_bundle(
    framework: str,
    days_back: int = Query(90, description="Number of days of evidence to collect")
) -> Dict[str, str]:
    """Trigger generation of a compliance audit bundle."""
    valid_frameworks = ["soc2", "iso27001", "hipaa", "gdpr"]
    if framework not in valid_frameworks:
        raise HTTPException(status_code=400, detail=f"Invalid framework. Must be one of {valid_frameworks}")
        
    job_id = str(uuid.uuid4())
    
    end_date = datetime.now(timezone.utc)
    start_date = end_date - timedelta(days=days_back)
    
    _jobs_store[job_id] = {
        "status": "pending",
        "framework": framework,
        "start_date": start_date,
        "end_date": end_date,
        "result": None
    }
    
    # In a real app we'd dispatch a background task, but we will run it inline for simplicity here
    collector = EvidenceCollector()
    generator = None
    
    if framework == "soc2":
        generator = SOC2BundleGenerator(collector)
    elif framework == "iso27001":
        generator = ISO27001BundleGenerator(collector)
    elif framework == "hipaa":
        generator = HIPAABundleGenerator(collector)
    elif framework == "gdpr":
        generator = GDPRBundleGenerator(collector)
        
    try:
        result = await generator.generate(start_date, end_date)
        _jobs_store[job_id]["status"] = "completed"
        _jobs_store[job_id]["result"] = result
    except Exception as exc:
        logger.error(f"Audit generation failed: {exc}")
        _jobs_store[job_id]["status"] = "failed"
        _jobs_store[job_id]["error"] = str(exc)

    return {"job_id": job_id, "status": _jobs_store[job_id]["status"]}

@router.get("/status/{job_id}", dependencies=[Depends(verify_admin)])
async def get_audit_status(job_id: str) -> Dict[str, Any]:
    """Check the status of an audit generation job."""
    if job_id not in _jobs_store:
        raise HTTPException(status_code=404, detail="Job not found")
        
    job = _jobs_store[job_id]
    return {
        "job_id": job_id,
        "status": job["status"],
        "framework": job["framework"]
    }

@router.get("/download/{job_id}", dependencies=[Depends(verify_admin)])
async def download_audit_bundle(job_id: str) -> Dict[str, Any]:
    """Download the completed audit bundle."""
    if job_id not in _jobs_store:
        raise HTTPException(status_code=404, detail="Job not found")
        
    job = _jobs_store[job_id]
    if job["status"] != "completed":
        raise HTTPException(status_code=400, detail="Job is not completed yet")
        
    return job["result"]
