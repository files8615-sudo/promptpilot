# ────────────────────────────────────────────────────────────────
# Prompt Intelligence Engine — Root Terraform Module
# ────────────────────────────────────────────────────────────────
# This is the infrastructure-as-code root for the Prompt Intelligence
# Platform.  All cloud resources are defined here or in sub-modules;
# nothing should ever be provisioned via the cloud console.
#
# Provider: GCP (Google Kubernetes Engine + Cloud SQL + Memorystore)
# Change the provider block to aws/azurerm if deploying to AWS/Azure.
# ────────────────────────────────────────────────────────────────

terraform {
  required_version = ">= 1.6.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.30"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.30"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 2.14"
    }
  }

  # Remote state — change to your own bucket
  backend "gcs" {
    bucket = "prompt-intel-tfstate"
    prefix = "terraform/state"
  }
}

# ── Variables ────────────────────────────────────────────────────

variable "project_id" {
  description = "GCP project ID"
  type        = string
}

variable "region" {
  description = "GCP region for all resources"
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "Deployment environment: staging | production"
  type        = string
  default     = "production"
  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be 'staging' or 'production'"
  }
}

variable "db_password" {
  description = "PostgreSQL admin password (use TF_VAR_db_password)"
  type        = string
  sensitive   = true
}

variable "api_image" {
  description = "Container image for the API"
  type        = string
  default     = "gcr.io/prompt-intel/api:latest"
}

variable "worker_image" {
  description = "Container image for the ARQ workers"
  type        = string
  default     = "gcr.io/prompt-intel/worker:latest"
}

# ── Provider Configuration ──────────────────────────────────────

provider "google" {
  project = var.project_id
  region  = var.region
}

data "google_client_config" "default" {}

# ── Modules ─────────────────────────────────────────────────────

module "network" {
  source      = "./modules/network"
  project_id  = var.project_id
  region      = var.region
  environment = var.environment
}

module "gke" {
  source               = "./modules/gke"
  project_id           = var.project_id
  region               = var.region
  environment          = var.environment
  network_id           = module.network.vpc_id
  subnet_id            = module.network.gke_subnet_id
  pods_range_name      = module.network.pods_range_name
  services_range_name  = module.network.services_range_name
}

module "database" {
  source       = "./modules/database"
  project_id   = var.project_id
  region       = var.region
  environment  = var.environment
  network_id   = module.network.vpc_id
  db_password  = var.db_password
}

module "redis" {
  source      = "./modules/redis"
  project_id  = var.project_id
  region      = var.region
  environment = var.environment
  network_id  = module.network.vpc_id
}

# ── Kubernetes provider from GKE cluster ────────────────────────

provider "kubernetes" {
  host                   = "https://${module.gke.cluster_endpoint}"
  token                  = data.google_client_config.default.access_token
  cluster_ca_certificate = base64decode(module.gke.cluster_ca_certificate)
}

provider "helm" {
  kubernetes {
    host                   = "https://${module.gke.cluster_endpoint}"
    token                  = data.google_client_config.default.access_token
    cluster_ca_certificate = base64decode(module.gke.cluster_ca_certificate)
  }
}

# ── Outputs ─────────────────────────────────────────────────────

output "gke_cluster_name" {
  value = module.gke.cluster_name
}

output "database_connection" {
  value     = module.database.connection_name
  sensitive = true
}

output "redis_queue_host" {
  value = module.redis.queue_host
}

output "redis_cache_host" {
  value = module.redis.cache_host
}
