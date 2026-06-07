import time
import numpy as np
from collections import deque

class ReliabilityMetrics:
    """Tracks latency percentiles and TPS across the cluster."""
    
    def __init__(self, window_size=10000):
        self.latency_buffer = deque(maxlen=window_size)
        self.errors = 0
        self.total_requests = 0
        self.start_time = time.time()
        
    def record(self, duration_ms: float, success: bool):
        self.total_requests += 1
        self.latency_buffer.append(duration_ms)
        if not success:
            self.errors += 1
            
    def compute_stats(self):
        duration = time.time() - self.start_time
        tps = self.total_requests / duration if duration > 0 else 0
        
        arr = np.array(self.latency_buffer)
        return {
            "tps": round(tps, 2),
            "p50": round(np.percentile(arr, 50), 2) if len(arr) else 0,
            "p99": round(np.percentile(arr, 99), 2) if len(arr) else 0,
            "p999": round(np.percentile(arr, 99.9), 2) if len(arr) else 0,
            "error_rate": round(self.errors / max(self.total_requests, 1), 4)
        }
