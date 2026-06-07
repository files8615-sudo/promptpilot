import { OrchestratorClient } from '@orchestrator/sdk';

// 1. Initialize the client
const client = new OrchestratorClient({
  apiKey: process.env.ORCHESTRATOR_API_KEY
});

async function main() {
  console.log("Initializing Enterprise Routing...");

  // 2. Fire your first prompt
  const response = await client.chat.completions.create({
    messages: [{ role: "user", content: "Write a React component for a pricing card." }],
    tenantId: "customer_456" // Spend tracked natively
  });

  console.log(`Response: ${response.choices[0].message.content}`);

  // 3. Inspect Routing Explainability
  console.log("\n--- Routing Transparency ---");
  console.log(`Selected Provider: ${response.orchestratorMetadata.provider}`);
  console.log(`Latency:           ${response.orchestratorMetadata.latencyMs}ms`);
  console.log(`Cost Billed:       $${response.orchestratorMetadata.costUsd}`);
  console.log(`Mode:              ${response.orchestratorMetadata.routingMode}`);
}

main().catch(console.error);
