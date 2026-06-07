#!/usr/bin/env python3
import json

# Load the REST test summary
with open('loadtest/results/rest_analyze_smoke_20260420_161014.summary.json') as f:
    data = json.load(f)

# Show key metrics
print("=" * 70)
print("REST /analyze-prompt Test Results (Smoke Profile)")
print("=" * 70)

# Get metrics
metrics = data.get('metrics', {})

# Contract failure details
if 'contract_failures' in metrics:
    cf = metrics['contract_failures']
    print(f"\nContract Failures Rate: {cf.get('values', {}).get('rate', 'N/A')}")

if 'correctness_failures' in metrics:
    df = metrics['correctness_failures']
    print(f"Correctness Failures Count: {df.get('values', {}).get('count', 'N/A')}")

if 'http_req_failed' in metrics:
    hrf = metrics['http_req_failed']
    print(f"HTTP Request Failed Rate: {hrf.get('values', {}).get('rate', 'N/A')}")

if 'response_errors' in metrics:
    re = metrics['response_errors']
    print(f"Response Errors Rate: {re.get('values', {}).get('rate', 'N/A')}")

# Response time
if 'http_req_duration' in metrics:
    hrd = metrics['http_req_duration']
    values = hrd.get('values', {})
    print(f"\nResponse Time Metrics:")
    print(f"  avg: {values.get('avg', 'N/A')}ms")
    print(f"  p95: {values.get('p(95)', 'N/A')}ms")
    print(f"  max: {values.get('max', 'N/A')}ms")

# Total requests
if 'http_reqs' in metrics:
    hr = metrics['http_reqs']
    print(f"\nTotal HTTP Requests: {hr.get('values', {}).get('count', 'N/A')}")

print("\n" + "=" * 70)
print("ANALYSIS:")
print("  ✓ HTTP requests completing (200 status, no connection errors)")
print("  ✗ 100% contract failure rate - response structure mismatch")
print("  ✗ Test expects fields that API isn't returning")
print("\nExpected Response Fields:")
print("  - best_prompt (string)")
print("  - execution_mode (string)")
print("  - analysis.task_type (string)")
print("  - cost_estimate")
print("  - mode_compliance")
print("  - predictability_report")
print("  - debugger_report (for successful result)")
print("  - compression_report (for successful result)")
print("  - scorecards (array)")
print("\n⚠  ACTION REQUIRED:")
print("  1. Check what /analyze-prompt actually returns")
print("  2. Either update API response OR fix test expectations")
print("=" * 70)
