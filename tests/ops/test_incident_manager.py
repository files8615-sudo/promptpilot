import pytest
from unittest.mock import AsyncMock, patch
from services.ops.incident_manager import IncidentManager, AlertSeverity

@pytest.mark.asyncio
async def test_incident_manager_deduplicates_alerts():
    manager = IncidentManager()
    
    with patch.object(manager, '_dispatch_pagerduty', new_callable=AsyncMock) as mock_pd:
        # First alert should trigger
        triggered = await manager.trigger_alert("slo_breach", AlertSeverity.CRITICAL, {"p95": 5000})
        assert triggered is True
        assert mock_pd.call_count == 1
        
        # Immediate second alert of same type should be deduplicated
        triggered2 = await manager.trigger_alert("slo_breach", AlertSeverity.CRITICAL, {"p95": 5200})
        assert triggered2 is False
        assert mock_pd.call_count == 1
