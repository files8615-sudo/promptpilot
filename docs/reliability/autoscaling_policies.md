**Autoscaling Policies**

Worker discovery:
- Workers maintain heartbeat keys `workers:<id>` using Redis `SETEX` with TTL `WORKER_HEARTBEAT_TTL`.
- External autoscaler queries count of alive worker keys to determine current pool size.

Scaling rules (k8s HPA via custom metrics):
- Target metric: `queue_depth / alive_workers` (desired per-worker backlog). Scale up when backlog per worker > threshold.
- Scale down when backlog per worker < low watermark and CPU is low.

Example HPA annotation (k8s): provide a custom metric adapter that queries Redis for `queue_depth` and `alive_workers`.
