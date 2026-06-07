import os
from orchestrator_sdk import OrchestratorClient

# 1. Initialize the client
client = OrchestratorClient(api_key=os.environ.get("ORCHESTRATOR_API_KEY"))

def main():
    print("Initializing Enterprise Routing...")

    # 2. Fire your first prompt
    # The platform automatically evaluates EQS, applies budget caps, and picks the best provider.
    response = client.chat.completions.create(
        messages=[{"role": "user", "content": "Explain quantum entanglement to a 5-year old."}],
        tenant_id="customer_123" # Automatically tracks spend and applies behavioral isolation
    )

    print(f"Response: {response.choices[0].message.content}")
    
    # 3. Transparent Explainability
    # See exactly why the platform made this routing decision
    print(f"\n--- Routing Transparency ---")
    print(f"Selected Provider: {response.orchestrator_metadata.provider}")
    print(f"EQS Score:         {response.orchestrator_metadata.eqs_score}")
    print(f"Cost Saved:        ${response.orchestrator_metadata.cost_saved_usd}")
    print(f"Cache Hit:         {response.orchestrator_metadata.cache_hit}")

if __name__ == "__main__":
    main()
