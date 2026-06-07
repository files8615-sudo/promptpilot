# System Overview
This file serves as the root entry point for AI agents exploring the Prompt Intelligence System.
The system is an Enterprise AI Inference Operating System, transitioning from a simple API wrapper to a complex Margin-Aware Routing and Caching pipeline.

## Purpose
To provide a highly scalable, tenant-isolated AI routing layer that optimizes cost (via the Efficiency Tax/BYOK model), latency, and reliability.

## Execution flow
User Request -> React Frontend / VS Code Extension -> FastAPI Backend -> Rate Limiting / Feature Flags -> 6-Layer Routing Pipeline -> LLM Provider -> Response Streaming.

## Critical abstractions
- `AIRoutingEconomicsEngine` (in `services/routing/engine.py`)
- `CostLedger` and `WalletGuard`
- `SemanticCache` (L1 Exact, L2/L3 Semantic)

## Business impact
Shifts the platform from eating API costs to monetizing optimization.
\n## Purpose
## Responsibilities
## Internal dependencies
## External dependencies
## Execution flow
## Request lifecycle
## Data flow
## Critical abstractions
## Interfaces/contracts
## Error handling
## Scaling concerns
## Security concerns
## Technical debt
## Future upgrade paths
## Related files
## Important environment variables
## Important classes/functions
## Business impact
## Cost implications\nTo be implemented.\n