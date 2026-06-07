from __future__ import annotations

from fastapi import APIRouter, HTTPException

from services.governance.policy_engine import get_policy_engine
from services.governance.approvals import get_approval_store

router = APIRouter(prefix='/gov', tags=['governance'])


@router.post('/policies')
async def add_policy(policy: dict):
    engine = get_policy_engine()
    engine.add_policy(policy)
    return {'ok': True, 'id': policy.get('id')}


@router.post('/approvals/{req_id}/approve')
async def approve_request(req_id: str):
    store = get_approval_store()
    r = store.get_request(req_id)
    if not r:
        raise HTTPException(status_code=404, detail='not found')
    store.set_status(req_id, 'approved')
    return {'ok': True, 'id': req_id}


@router.post('/approvals/{req_id}/deny')
async def deny_request(req_id: str):
    store = get_approval_store()
    r = store.get_request(req_id)
    if not r:
        raise HTTPException(status_code=404, detail='not found')
    store.set_status(req_id, 'denied')
    return {'ok': True, 'id': req_id}


@router.get('/approvals/{req_id}')
async def get_request(req_id: str):
    store = get_approval_store()
    r = store.get_request(req_id)
    if not r:
        raise HTTPException(status_code=404, detail='not found')
    return r
