#!/usr/bin/env bash
# Example curl request to the test endpoint
curl -X POST http://localhost:5000/test/generate \
  -H "Content-Type: application/json" \
  -d '{"prompt":"Hello, please summarize the latest news."}'
