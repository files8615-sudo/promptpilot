import requests
from typing import Dict, Any, Optional

class OrchestratorClient:
    """
    Python SDK for the Orchestration Platform.
    Allows developers to easily trigger workflows, route prompts, and fetch telemetry.
    """
    def __init__(self, api_key: str, base_url: str = "https://api.orchestrator.internal"):
        self.api_key = api_key
        self.base_url = base_url
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {self.api_key}"})

    def route_prompt(self, messages: list, tenant_id: str) -> Dict[str, Any]:
        """
        Submits a prompt through the intelligent routing engine.
        """
        response = self.session.post(
            f"{self.base_url}/v1/route",
            json={"messages": messages, "tenant_id": tenant_id}
        )
        response.raise_for_status()
        return response.json()

    def get_tenant_billing(self, tenant_id: str) -> Dict[str, Any]:
        """
        Retrieves real-time spend and budget caps for a tenant.
        """
        response = self.session.get(f"{self.base_url}/v1/billing/usage?tenant_id={tenant_id}")
        response.raise_for_status()
        return response.json()
