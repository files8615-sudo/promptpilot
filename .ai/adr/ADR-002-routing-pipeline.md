# ADR 002: 6-Layer Routing Pipeline

## Problem Statement
The original 14-rule monolithic decision tree in `engine.py` became unmaintainable and impossible to unit test effectively.

## Decision Made
Refactor into a strict Chain of Responsibility pattern.
Layers: Cache -> Compress -> Safety -> Economics -> Reliability.

## Scalability Impact
Allows horizontal scaling of individual layers (e.g., dedicating specific workers just for the semantic caching layer).