# ── Production Environment Values ────────────────────────────────
# Copy to terraform.tfvars and fill in real values before `terraform apply`

project_id  = "prompt-intel-prod"
region      = "us-central1"
environment = "production"

# Set via environment variable:  export TF_VAR_db_password="..."
# db_password = ""

api_image    = "gcr.io/prompt-intel-prod/api:v2.5.0"
worker_image = "gcr.io/prompt-intel-prod/worker:v2.5.0"
