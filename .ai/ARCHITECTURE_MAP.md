# Architecture Map

## Overview
- **Frontend**: React, Vite, Tailwind.
- **Backend**: FastAPI, Python 3.8+.
- **Database**: PostgreSQL (relational), Redis (caching/websockets), SQLite/VectorDB (Semantic Cache).
- **Routing**: 6-Layer Chain of Responsibility.
- **Extensions**: VS Code Extension (Layered Memory architecture).

## Data flow
`Frontend (JWT Auth)` -> `FastAPI /api/*` -> `Middleware (dependencies.py)` -> `Routing Engine` -> `LLM Integration`.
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