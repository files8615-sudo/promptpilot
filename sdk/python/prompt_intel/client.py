import httpx
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

class RoutingRequest(BaseModel):
    prompt: str
    tenant_id: str
    org_id: str
    model_preferences: Optional[List[str]] = None
    max_cost: Optional[float] = None
    latency_budget_ms: Optional[int] = None

class RoutingResponse(BaseModel):
    response_text: str
    provider_id: str
    model_id: str
    usage: Dict[str, Any]
    cached: bool
    latency_ms: int

class PromptIntelClient:
    """Unified Python SDK for the Prompt Intelligence Enterprise Platform."""
    
    def __init__(self, api_key: str, base_url: str = "https://api.prompt-intel.com/v1"):
        self.api_key = api_key
        self.base_url = base_url
        self.client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=httpx.Timeout(30.0)
        )

    async def route_prompt(self, request: RoutingRequest) -> RoutingResponse:
        """Submit a prompt for optimal routing and execution."""
        response = await self.client.post(
            f"{self.base_url}/route",
            json=request.model_dump(exclude_none=True)
        )
        response.raise_for_status()
        return RoutingResponse.model_validate(response.json())

    async def close(self):
        await self.client.aclose()
