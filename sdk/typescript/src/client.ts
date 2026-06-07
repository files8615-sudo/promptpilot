export interface RoutingRequest {
  prompt: string;
  tenant_id: string;
  org_id: string;
  model_preferences?: string[];
  max_cost?: number;
  latency_budget_ms?: number;
}

export interface RoutingResponse {
  response_text: string;
  provider_id: string;
  model_id: string;
  usage: {
    tokens_in: number;
    tokens_out: number;
    cost_usd: number;
  };
  cached: boolean;
  latency_ms: number;
}

export class PromptIntelClient {
  private apiKey: string;
  private baseUrl: string;

  constructor(apiKey: string, baseUrl: string = "https://api.prompt-intel.com/v1") {
    this.apiKey = apiKey;
    this.baseUrl = baseUrl;
  }

  async routePrompt(request: RoutingRequest): Promise<RoutingResponse> {
    const res = await fetch(`${this.baseUrl}/route`, {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${this.apiKey}`,
        "Content-Type": "application/json"
      },
      body: JSON.stringify(request)
    });

    if (!res.ok) {
      throw new Error(`PromptIntel API Error: ${res.status} ${res.statusText}`);
    }
    return res.json() as Promise<RoutingResponse>;
  }
}
