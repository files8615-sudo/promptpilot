# ────────────────────────────────────────────────────────────────
# VPC + Subnets — Private networking with secondary ranges for GKE
# ────────────────────────────────────────────────────────────────

variable "project_id"  { type = string }
variable "region"      { type = string }
variable "environment" { type = string }

resource "google_compute_network" "vpc" {
  name                    = "prompt-intel-${var.environment}"
  auto_create_subnetworks = false
  project                 = var.project_id
}

resource "google_compute_subnetwork" "gke" {
  name          = "gke-${var.environment}"
  ip_cidr_range = "10.10.0.0/20"   # 4,094 node IPs
  region        = var.region
  network       = google_compute_network.vpc.id
  project       = var.project_id

  # GKE VPC-native pod/service CIDRs
  secondary_ip_range {
    range_name    = "pods"
    ip_cidr_range = "10.20.0.0/14"    # 262,142 pod IPs
  }
  secondary_ip_range {
    range_name    = "services"
    ip_cidr_range = "10.24.0.0/20"    # 4,094 service IPs
  }

  private_ip_google_access = true

  log_config {
    aggregation_interval = "INTERVAL_5_SEC"
    flow_sampling        = 0.5
    metadata             = "INCLUDE_ALL_METADATA"
  }
}

# ── Private Services Access (for Cloud SQL / Memorystore) ───────

resource "google_compute_global_address" "private_ip_range" {
  name          = "private-ip-range-${var.environment}"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = 16
  network       = google_compute_network.vpc.id
  project       = var.project_id
}

resource "google_service_networking_connection" "private_vpc_connection" {
  network                 = google_compute_network.vpc.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.private_ip_range.name]
}

# ── Cloud NAT for egress from private GKE nodes ────────────────

resource "google_compute_router" "nat_router" {
  name    = "nat-router-${var.environment}"
  region  = var.region
  network = google_compute_network.vpc.id
  project = var.project_id
}

resource "google_compute_router_nat" "nat" {
  name                               = "nat-${var.environment}"
  router                             = google_compute_router.nat_router.name
  region                             = var.region
  project                            = var.project_id
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"

  log_config {
    enable = true
    filter = "ERRORS_ONLY"
  }
}

# ── Firewall: deny all ingress by default, allow health checks ──

resource "google_compute_firewall" "allow_health_checks" {
  name    = "allow-health-checks-${var.environment}"
  network = google_compute_network.vpc.id
  project = var.project_id

  allow {
    protocol = "tcp"
    ports    = ["8000", "8001", "443"]
  }

  # GCP health check probe IP ranges
  source_ranges = ["130.211.0.0/22", "35.191.0.0/16"]
  target_tags   = ["gke-node"]
}

# ── Outputs ─────────────────────────────────────────────────────

output "vpc_id" {
  value = google_compute_network.vpc.id
}

output "gke_subnet_id" {
  value = google_compute_subnetwork.gke.id
}

output "pods_range_name" {
  value = "pods"
}

output "services_range_name" {
  value = "services"
}
