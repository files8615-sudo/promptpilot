"""
Financial Reporting FastAPI Router
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel

from workers.daily_financial_jobs import DailyFinancialJobs
from dependencies import get_db, get_redis, require_admin

log = logging.getLogger(__name__)
router = APIRouter(prefix="/financial", tags=["financial-reports"])


@router.post("/reports/run")
async def run_financial_report(
    date: Optional[str] = Query(None, regex=r"^\d{4}-\d{2}-\d{2}$"),
    _=Depends(require_admin),
):
    """Manually trigger daily financial jobs for a given date."""
    jobs = DailyFinancialJobs()
    await jobs.run_all(date)
    return {"status": "triggered", "date": date}


@router.get("/reports/{date}/{report_type}/export.csv")
async def export_report_csv(
    date: str,
    report_type: str,
    _=Depends(require_admin),
    db=Depends(get_db),
    redis=Depends(get_redis),
):
    jobs = DailyFinancialJobs()
    jobs._redis = redis
    csv_data = await jobs.export_csv(date, report_type)
    if not csv_data:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Report not found")
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={report_type}_{date}.csv"},
    )
