# ────────────────────────────────────────────────────────────────
# Memorystore Redis — Decoupled Queue + Cache Instances
# ────────────────────────────────────────────────────────────────
# Two independent Redis instances matching the Phase 3 split:
#   - redis-queue: STANDARD tier (HA with replica), persistence on
#   - redis-cache: BASIC tier (no replica needed), ephemeral
# ────────────────────────────────────────────────────────────────

variable "project_id"  { type = string }
variable "region"      { type = string }
variable "environment" { type = string }
variable "network_id"  { type = string }

# ── Redis Queue: durable, replicated, fail-closed ───────────────

resource "google_redis_instance" "queue" {
  name           = "redis-queue-${var.environment}"
  tier           = "STANDARD_HA"     # Automatic failover with replica
  memory_size_gb = var.environment == "production" ? 4 : 1
  region         = var.region
  project        = var.project_id

  # Private Service Connect
  authorized_network = var.network_id
  connect_mode       = "PRIVATE_SERVICE_ACCESS"

  redis_version = "REDIS_7_2"

  redis_configs = {
    maxmemory-policy = "noeviction"   # Never drop job payloads
    notify-keyspace-events = "Ex"     # Enable expiry notifications for ARQ
  }

  # Persistence: RDB snapshots every 60s
  persistence_config {
    persistence_mode    = "RDB"
    rdb_snapshot_period = "ONE_HOUR"
  }

  maintenance_policy {
    weekly_maintenance_window {
      day = "SUNDAY"
      start_time {
        hours   = 3
        minutes = 0
      }
    }
  }

  labels = {
    environment = var.environment
    role        = "queue"
  }
}

# ── Redis Cache: ephemeral, auto-evicting, cost-optimized ───────

resource "google_redis_instance" "cache" {
  name           = "redis-cache-${var.environment}"
  tier           = "BASIC"          # No replica — ephemeral data
  memory_size_gb = var.environment == "production" ? 2 : 1
  region         = var.region
  project        = var.project_id

  authorized_network = var.network_id
  connect_mode       = "PRIVATE_SERVICE_ACCESS"

  redis_version = "REDIS_7_2"

  redis_configs = {
    maxmemory-policy = "allkeys-lru"   # Evict least-recently-used keys
  }

  labels = {
    environment = var.environment
    role        = "cache"
  }
}

# ── Outputs ─────────────────────────────────────────────────────

output "queue_host" {
  value = google_redis_instance.queue.host
}

output "queue_port" {
  value = google_redis_instance.queue.port
}

output "cache_host" {
  value = google_redis_instance.cache.host
}

output "cache_port" {
  value = google_redis_instance.cache.port
}
