Prometheus Adapter Integration
==============================

Purpose
-------
Map the Prometheus metric `queue_backlog_per_worker` into an external metric consumable by Kubernetes HPA via prometheus-adapter.

Files
-----
- k8s/prometheus-adapter-config.yaml — sample ConfigMap rules for the adapter
- k8s/metrics-sidecar-deployment.yaml — example deployment to run the sidecar alongside workers

Prometheus scrape config (example)
---------------------------------
Add a scrape job to Prometheus to collect metrics from the sidecar. Example Prometheus `scrape_configs` snippet:

scrape_configs:
  - job_name: 'prompt-queue-sidecar'
    static_configs:
      - targets: ['prompt-workers.default.svc.cluster.local:9101']
        labels:
          app: prompt-engine

Adapter rule
------------
The included ConfigMap `k8s/prometheus-adapter-config.yaml` maps the Prometheus timeseries `queue_backlog_per_worker` to an external metric named `queue_backlog_per_worker`.

HPA example
-----------
The HPA manifest `k8s/worker-hpa.yaml` references the external metric `queue_backlog_per_worker` and will scale the `prompt-engine-workers` Deployment accordingly.

Notes
-----
- Ensure Prometheus is scraping the sidecar and that prometheus-adapter is configured to query that Prometheus instance.
- `queue_backlog_per_worker` must be exposed as a gauge; the sidecar provides this on port 9101 by default.
- If the external metric is not available, HPA will fall back to CPU-based scaling (see HPA manifest).
