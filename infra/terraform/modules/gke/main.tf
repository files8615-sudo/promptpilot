# ────────────────────────────────────────────────────────────────
# GKE Cluster — Regional, Multi-AZ, Private, Autopilot-Ready
# ────────────────────────────────────────────────────────────────
# Deploys a REGIONAL GKE cluster spanning 3 availability zones.
# Private nodes: no public IPs on worker VMs.
# Binary Authorization + Shielded Nodes + Workload Identity.
# ────────────────────────────────────────────────────────────────

variable "project_id"          { type = string }
variable "region"              { type = string }
variable "environment"         { type = string }
variable "network_id"          { type = string }
variable "subnet_id"           { type = string }
variable "pods_range_name"     { type = string }
variable "services_range_name" { type = string }

locals {
  cluster_name = "prompt-intel-${var.environment}"
}

resource "google_container_cluster" "primary" {
  name     = local.cluster_name
  location = var.region          # Regional → automatic multi-AZ
  project  = var.project_id

  # Don't create a default node pool — we manage our own
  remove_default_node_pool = true
  initial_node_count       = 1

  network    = var.network_id
  subnetwork = var.subnet_id

  # VPC-native networking
  ip_allocation_policy {
    cluster_secondary_range_name  = var.pods_range_name
    services_secondary_range_name = var.services_range_name
  }

  # Private cluster: nodes have no public IPs
  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = false     # Allow kubectl from authorized networks
    master_ipv4_cidr_block  = "172.16.0.0/28"
  }

  # Security hardening
  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  binary_authorization {
    evaluation_mode = "PROJECT_SINGLETON_POLICY_ENFORCE"
  }

  # Maintenance window: Sunday 02:00–06:00 UTC
  maintenance_policy {
    recurring_window {
      start_time = "2026-01-01T02:00:00Z"
      end_time   = "2026-01-01T06:00:00Z"
      recurrence = "FREQ=WEEKLY;BYDAY=SU"
    }
  }

  # Release channel for automatic patch upgrades
  release_channel {
    channel = "REGULAR"
  }

  # Cluster-level logging and monitoring
  logging_config {
    enable_components = ["SYSTEM_COMPONENTS", "WORKLOADS"]
  }

  monitoring_config {
    enable_components = ["SYSTEM_COMPONENTS"]
    managed_prometheus {
      enabled = true
    }
  }

  # Network policy enforcement
  network_policy {
    enabled  = true
    provider = "CALICO"
  }

  # Addons
  addons_config {
    http_load_balancing {
      disabled = false
    }
    horizontal_pod_autoscaling {
      disabled = false
    }
    network_policy_config {
      disabled = false
    }
  }

  lifecycle {
    ignore_changes = [initial_node_count]
  }
}

# ── API Node Pool: optimized for latency-sensitive API pods ─────

resource "google_container_node_pool" "api_pool" {
  name       = "api-pool"
  location   = var.region
  cluster    = google_container_cluster.primary.name
  project    = var.project_id

  # Multi-AZ: GKE regional clusters automatically spread across 3 zones
  node_count = 2    # 2 per zone × 3 zones = 6 baseline nodes

  autoscaling {
    min_node_count = 1   # per zone
    max_node_count = 10  # per zone → max 30 nodes
  }

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    preemptible  = false    # Production: no preemptible for API
    machine_type = "e2-standard-4"   # 4 vCPU, 16 GB RAM
    disk_size_gb = 50
    disk_type    = "pd-ssd"

    # Workload Identity
    service_account = google_service_account.gke_nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]

    # Shielded VM
    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }

    labels = {
      workload    = "api"
      environment = var.environment
    }

    taint {
      key    = "workload"
      value  = "api"
      effect = "NO_SCHEDULE"
    }

    tags = ["gke-node", "api-node"]

    metadata = {
      disable-legacy-endpoints = "true"
    }
  }

  upgrade_settings {
    max_surge       = 1
    max_unavailable = 0    # Zero downtime upgrades
  }
}

# ── Worker Node Pool: burst-capable for LLM-heavy jobs ──────────

resource "google_container_node_pool" "worker_pool" {
  name       = "worker-pool"
  location   = var.region
  cluster    = google_container_cluster.primary.name
  project    = var.project_id

  node_count = 1    # 1 per zone × 3 zones = 3 baseline

  autoscaling {
    min_node_count = 1
    max_node_count = 8   # per zone → max 24 worker nodes
  }

  management {
    auto_repair  = true
    auto_upgrade = true
  }

  node_config {
    preemptible  = true     # Workers tolerate preemption — jobs are retryable
    machine_type = "e2-standard-4"
    disk_size_gb = 50
    disk_type    = "pd-ssd"

    service_account = google_service_account.gke_nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]

    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }

    labels = {
      workload    = "worker"
      environment = var.environment
    }

    taint {
      key    = "workload"
      value  = "worker"
      effect = "NO_SCHEDULE"
    }

    tags = ["gke-node", "worker-node"]

    metadata = {
      disable-legacy-endpoints = "true"
    }
  }

  upgrade_settings {
    max_surge       = 2
    max_unavailable = 1    # Workers can tolerate brief unavailability
  }
}

# ── GKE Service Account ────────────────────────────────────────

resource "google_service_account" "gke_nodes" {
  account_id   = "gke-nodes-${var.environment}"
  display_name = "GKE Node Service Account (${var.environment})"
  project      = var.project_id
}

resource "google_project_iam_member" "gke_log_writer" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.gke_nodes.email}"
}

resource "google_project_iam_member" "gke_metric_writer" {
  project = var.project_id
  role    = "roles/monitoring.metricWriter"
  member  = "serviceAccount:${google_service_account.gke_nodes.email}"
}

resource "google_project_iam_member" "gke_artifact_reader" {
  project = var.project_id
  role    = "roles/artifactregistry.reader"
  member  = "serviceAccount:${google_service_account.gke_nodes.email}"
}

# ── Outputs ─────────────────────────────────────────────────────

output "cluster_name" {
  value = google_container_cluster.primary.name
}

output "cluster_endpoint" {
  value     = google_container_cluster.primary.endpoint
  sensitive = true
}

output "cluster_ca_certificate" {
  value     = google_container_cluster.primary.master_auth[0].cluster_ca_certificate
  sensitive = true
}
