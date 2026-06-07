export interface RouteConfig {
  tenantId: string;
  messages: Array<{ role: string; content: string }>;
}

export interface BillingInfo {
  spendUsd: number;
  capUsd: number;
  utilizationPct: number;
}

export class OrchestratorClient {
  private apiKey: string;
  private baseUrl: string;

  constructor(apiKey: string, baseUrl: string = "https://api.orchestrator.internal") {
    this.apiKey = apiKey;
    this.baseUrl = baseUrl;
  }

  async routePrompt(config: RouteConfig): Promise<any> {
    const response = await fetch(`${this.baseUrl}/v1/route`, {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${this.apiKey}`,
        "Content-Type": "application/json"
      },
      body: JSON.stringify(config)
    });
    
    if (!response.ok) {
      throw new Error(`Routing failed: ${response.statusText}`);
    }
    return response.json();
  }

  async getTenantBilling(tenantId: string): Promise<BillingInfo> {
    const response = await fetch(`${this.baseUrl}/v1/billing/usage?tenant_id=${tenantId}`, {
      headers: { "Authorization": `Bearer ${this.apiKey}` }
    });
    return response.json();
  }
}
