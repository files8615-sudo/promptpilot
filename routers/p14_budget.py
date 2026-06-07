import logging
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from pydantic import BaseModel

from dependencies import get_db
from services.auth_service import get_current_user_required

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/billing", tags=["P14 Budget"])

class BudgetUpdate(BaseModel):
    monthly_cap_usd: float
    throttle_at_pct: float
    hard_stop_at_pct: float
    auto_throttle_enabled: bool
    notify_at_pct: str

class CreditAdd(BaseModel):
    org_id: str
    credits_usd: float

class EnforceThrottle(BaseModel):
    org_id: str

@router.get("/usage")
async def get_usage(
    org_id: str = Query(...),
    period: str = Query(...), # YYYY-MM
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user_required)
):
    try:
        stmt = text("SELECT spend_usd, request_count FROM org_spend_tracking WHERE org_id = :org_id AND billing_period = :period")
        res = await db.execute(stmt, {"org_id": org_id, "period": period})
        row = res.fetchone()
        
        spend = float(row[0]) if row else 0.0
        reqs = int(row[1]) if row else 0
        
        # Breakdown
        stmt_breakdown = text("""
            SELECT provider_id, model_id, SUM(cost_usd), SUM(tokens_in + tokens_out)
            FROM routing_outcomes_dataset
            WHERE org_id = :org_id AND to_char(routed_at, 'YYYY-MM') = :period
            GROUP BY provider_id, model_id
        """)
        bd_res = await db.execute(stmt_breakdown, {"org_id": org_id, "period": period})
        breakdown = [
            {"provider": r[0], "model": r[1], "cost_usd": float(r[2]), "tokens": int(r[3])}
            for r in bd_res.fetchall()
        ]
        
        return {
            "period": period,
            "total_spend_usd": spend,
            "total_requests": reqs,
            "breakdown": breakdown
        }
    except Exception as e:
        logger.error(f"Error in /usage: {e}")
        raise HTTPException(status_code=500, detail="Error fetching usage")

@router.get("/budgets")
async def get_budgets(
    org_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user_required)
):
    try:
        from datetime import datetime, timezone
        period = datetime.now(timezone.utc).strftime("%Y-%m")
        
        stmt = text("SELECT monthly_cap_usd, throttle_at_pct, hard_stop_at_pct, prepaid_credits_usd FROM org_budget_caps WHERE org_id = :org_id")
        res = await db.execute(stmt, {"org_id": org_id})
        row = res.fetchone()
        
        cap = float(row[0]) if row and row[0] is not None else 10000.0
        throttle_pct = float(row[1]) if row else 0.8
        stop_pct = float(row[2]) if row else 1.0
        credits = float(row[3]) if row and row[3] is not None else 0.0
        
        stmt_spend = text("SELECT spend_usd FROM org_spend_tracking WHERE org_id = :org_id AND billing_period = :period")
        res_spend = await db.execute(stmt_spend, {"org_id": org_id, "period": period})
        row_spend = res_spend.fetchone()
        spend = float(row_spend[0]) if row_spend else 0.0
        
        utilization = spend / cap if cap > 0 else 0
        status = "normal"
        if utilization >= stop_pct:
            status = "hard_stopped"
        elif utilization >= throttle_pct:
            status = "throttled"
        elif utilization >= 0.5:
            status = "warning"
            
        return {
            "monthly_cap_usd": cap,
            "current_spend_usd": spend,
            "prepaid_credits_usd": credits,
            "utilization_pct": utilization,
            "status": status
        }
    except Exception as e:
        logger.error(f"Error in /budgets: {e}")
        raise HTTPException(status_code=500, detail="Error fetching budgets")

@router.put("/budgets/{org_id}")
async def update_budget(
    org_id: str,
    payload: BudgetUpdate,
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user_required)
):
    try:
        stmt = text("""
            INSERT INTO org_budget_caps (org_id, monthly_cap_usd, throttle_at_pct, hard_stop_at_pct, auto_throttle_enabled, notify_at_pct)
            VALUES (:org_id, :cap, :t_pct, :h_pct, :auto_t, :notify)
            ON CONFLICT (org_id) DO UPDATE SET
            monthly_cap_usd = EXCLUDED.monthly_cap_usd,
            throttle_at_pct = EXCLUDED.throttle_at_pct,
            hard_stop_at_pct = EXCLUDED.hard_stop_at_pct,
            auto_throttle_enabled = EXCLUDED.auto_throttle_enabled,
            notify_at_pct = EXCLUDED.notify_at_pct,
            updated_at = NOW()
        """)
        await db.execute(stmt, {
            "org_id": org_id,
            "cap": payload.monthly_cap_usd,
            "t_pct": payload.throttle_at_pct,
            "h_pct": payload.hard_stop_at_pct,
            "auto_t": payload.auto_throttle_enabled,
            "notify": payload.notify_at_pct
        })
        await db.commit()
        return {"status": "success"}
    except Exception as e:
        logger.error(f"Error in /budgets update: {e}")
        await db.rollback()
        raise HTTPException(status_code=500, detail="Error updating budget")

@router.get("/forecast")
async def get_forecast(
    org_id: str = Query(...),
    periods: int = Query(3),
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user_required)
):
    try:
        stmt = text("""
            SELECT forecast_period, predicted_spend_usd, will_exceed_cap, days_until_cap
            FROM spend_forecasts
            WHERE org_id = :org_id
            ORDER BY forecast_period ASC LIMIT :periods
        """)
        res = await db.execute(stmt, {"org_id": org_id, "periods": periods})
        rows = res.fetchall()
        
        if not rows:
            # Linear fallback
            from datetime import datetime, timezone
            period = datetime.now(timezone.utc).strftime("%Y-%m")
            stmt_spend = text("SELECT spend_usd FROM org_spend_tracking WHERE org_id = :org_id AND billing_period = :period")
            res_spend = await db.execute(stmt_spend, {"org_id": org_id, "period": period})
            r_spend = res_spend.fetchone()
            spend = float(r_spend[0]) if r_spend else 0.0
            
            day = datetime.now(timezone.utc).day
            daily_avg = spend / day if day > 0 else 0
            predicted = daily_avg * 30
            
            return {
                "forecasts": [{
                    "period": period,
                    "predicted_spend_usd": predicted,
                    "is_fallback": True
                }]
            }
        
        forecasts = [
            {"period": r[0], "predicted_spend_usd": float(r[1]), "will_exceed_cap": r[2], "days_until_cap": r[3]}
            for r in rows
        ]
        return {"forecasts": forecasts}
    except Exception as e:
        logger.error(f"Error in /forecast: {e}")
        raise HTTPException(status_code=500, detail="Error fetching forecast")

@router.get("/reconciliation")
async def get_reconciliation(
    provider: str = Query(...),
    period: str = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user_required)
):
    try:
        stmt = text("SELECT platform_cost_usd, provider_cost_usd, delta_usd, status FROM provider_reconciliations WHERE provider_id = :prov AND billing_period = :period")
        res = await db.execute(stmt, {"prov": provider, "period": period})
        row = res.fetchone()
        
        if row:
            return {
                "platform_cost_usd": float(row[0]),
                "provider_cost_usd": float(row[1]),
                "delta_usd": float(row[2]),
                "status": row[3]
            }
        return {"status": "not_found"}
    except Exception as e:
        logger.error(f"Error in /reconciliation: {e}")
        raise HTTPException(status_code=500, detail="Error fetching reconciliation")

@router.post("/credits")
async def add_credits(
    payload: CreditAdd,
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user_required)
):
    try:
        stmt = text("""
            UPDATE org_budget_caps 
            SET prepaid_credits_usd = COALESCE(prepaid_credits_usd, 0) + :credits 
            WHERE org_id = :org_id
        """)
        res = await db.execute(stmt, {"credits": payload.credits_usd, "org_id": payload.org_id})
        if res.rowcount == 0:
            # Need to insert if missing
            insert_stmt = text("""
                INSERT INTO org_budget_caps (org_id, prepaid_credits_usd) 
                VALUES (:org_id, :credits)
            """)
            await db.execute(insert_stmt, {"org_id": payload.org_id, "credits": payload.credits_usd})
        await db.commit()
        return {"status": "success", "added_credits": payload.credits_usd}
    except Exception as e:
        logger.error(f"Error in /credits: {e}")
        await db.rollback()
        raise HTTPException(status_code=500, detail="Error adding credits")

@router.post("/enforce-throttle")
async def enforce_throttle(
    payload: EnforceThrottle,
    db: AsyncSession = Depends(get_db),
    current_user = Depends(get_current_user_required)
):
    try:
        from services.billing.enforcement import BillingEnforcement
        enforcer = BillingEnforcement(db)
        await enforcer.check_and_alert(payload.org_id)
        return {"status": "checked"}
    except Exception as e:
        logger.error(f"Error in /enforce-throttle: {e}")
        raise HTTPException(status_code=500, detail="Error enforcing throttle")
