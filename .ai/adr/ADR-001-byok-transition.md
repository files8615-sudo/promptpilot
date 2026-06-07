# ADR 001: Bring Your Own Key (BYOK) Transition

## Problem Statement
The platform was absorbing raw API costs, leading to negative margins on power users. Token markups are a race to the bottom.

## Decision Made
Transition to a BYOK model. Users pay a flat subscription for the "Inference OS" features (Routing, Caching, Context Compression) and plug in their own OpenAI/Anthropic keys for raw compute.

## Tradeoffs
- Pros: Eliminates variable COGS risk. Aligns business incentives with user incentives (both want to minimize tokens).
- Cons: Higher friction onboarding.