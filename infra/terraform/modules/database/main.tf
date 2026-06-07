# ────────────────────────────────────────────────────────────────
# Cloud SQL PostgreSQL — HA, Multi-AZ, PITR, pgvector
# ────────────────────────────────────────────────────────────────
# Deploys a Cloud SQL PostgreSQL 16 instance with:
#   - Regional HA (automatic failover across zones)
#   - Point-in-time recovery (PITR) with 30-day retention
#   - Private IP only (no public endpoint)
#   - pgvector extension enabled
#   - Read replica for analytics queries
# ────────────────────────────────────────────────────────────────

variable "project_id"  { type = string }
variable "region"      { type = string }
variable "environment" { type = string }
variable "network_id"  { type = string }
variable "db_password"  {
  type      = string
  sensitive = true
}

locals {
  instance_name = "prompt-intel-db-${var.environment}"
  # Tier sizing by environment
  tier = var.environment == "production" ? "db-custom-4-16384" : "db-custom-2-8192"
}

resource "google_sql_database_instance" "primary" {
  name             = local.instance_name
  database_version = "POSTGRES_16"
  region           = var.region
  project          = var.project_id

  # Delete protection — prevent accidental destruction
  deletion_protection = var.environment == "production"

  settings {
    tier              = local.tier
    availability_type = "REGIONAL"    # Multi-AZ HA with automatic failover
    disk_type         = "PD_SSD"
    disk_size         = 100           # GB, auto-grows
    disk_autoresize   = true
    disk_autoresize_limit = 500       # GB max

    # Private IP only — no public endpoint
    ip_configuration {
      ipv4_enabled    = false
      private_network = var.network_id
    }

    # Backup & PITR
    backup_configuration {
      enabled                        = true
      start_time                     = "03:00"    # 03:00 UTC daily
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7
      backup_retention_settings {
        retained_backups = 30
        retention_unit   = "COUNT"
      }
    }

    # Maintenance window: Tuesday 04:00 UTC
    maintenance_window {
      day          = 3    # Tuesday
      hour         = 4
      update_track = "stable"
    }

    # Database flags — production-tuned
    database_flags {
      name  = "max_connections"
      value = "1500"
    }
    database_flags {
      name  = "shared_buffers"
      value = "4194304"    # 4 GB in 8K pages (25% of 16 GB RAM)
    }
    database_flags {
      name  = "effective_cache_size"
      value = "12582912"   # 12 GB in 8K pages (75% of RAM)
    }
    database_flags {
      name  = "work_mem"
      value = "4096"       # 4 MB per sort operation
    }
    database_flags {
      name  = "log_min_duration_statement"
      value = "1000"       # Log queries > 1s
    }
    database_flags {
      name  = "cloudsql.enable_pgvector"
      value = "on"
    }

    insights_config {
      query_insights_enabled  = true
      query_string_length     = 4096
      record_application_tags = true
      record_client_address   = false   # Privacy
    }

    user_labels = {
      environment = var.environment
      service     = "prompt-intelligence"
    }
  }
}

# ── Application Database ────────────────────────────────────────

resource "google_sql_database" "appdb" {
  name     = "prompt_intel"
  instance = google_sql_database_instance.primary.name
  project  = var.project_id
}

# ── Application User ────────────────────────────────────────────

resource "google_sql_user" "appuser" {
  name     = "appuser"
  instance = google_sql_database_instance.primary.name
  password = var.db_password
  project  = var.project_id
}

# ── Read Replica for analytics queries ──────────────────────────

resource "google_sql_database_instance" "read_replica" {
  count = var.environment == "production" ? 1 : 0

  name                 = "${local.instance_name}-replica"
  database_version     = "POSTGRES_16"
  region               = var.region
  project              = var.project_id
  master_instance_name = google_sql_database_instance.primary.name

  replica_configuration {
    failover_target = false
  }

  settings {
    tier              = local.tier
    availability_type = "ZONAL"     # Replica doesn't need its own HA
    disk_type         = "PD_SSD"
    disk_size         = 100
    disk_autoresize   = true

    ip_configuration {
      ipv4_enabled    = false
      private_network = var.network_id
    }

    database_flags {
      name  = "max_connections"
      value = "500"
    }

    insights_config {
      query_insights_enabled  = true
      query_string_length     = 4096
      record_application_tags = true
    }

    user_labels = {
      environment = var.environment
      role        = "read-replica"
    }
  }
}

# ── Outputs ─────────────────────────────────────────────────────

output "connection_name" {
  value = google_sql_database_instance.primary.connection_name
}

output "private_ip" {
  value = google_sql_database_instance.primary.private_ip_address
}

output "replica_private_ip" {
  value = var.environment == "production" ? google_sql_database_instance.read_replica[0].private_ip_address : ""
}
