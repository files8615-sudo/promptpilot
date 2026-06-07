import urllib.request

METRICS_API = "http://localhost:8000/metrics"

def validate_metrics():
    print("🚀 Polling Prometheus Scraper endpoint...")
    try:
        response = urllib.request.urlopen(METRICS_API)
        data = response.read().decode('utf-8')
        
        required_metrics = [
            "llm_cost_total_usd",
            "ws_disconnects_total",
            "ws_messages_sent_total"
        ]
        
        missing = []
        for metric in required_metrics:
            if metric not in data:
                missing.append(metric)
                
        if missing:
            print(f"❌ METRIC FAIL: Missing global registrations: {missing}")
        else:
            print("✅ METRIC PASS: Global registry populated. Dashboards ready.")
            
    except Exception as e:
         print(f"❌ Connection FAIL: Make sure FastAPI is running. Exception: {e}")

if __name__ == "__main__":
    validate_metrics()
