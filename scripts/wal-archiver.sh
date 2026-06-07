#!/bin/bash
set -e

# PostgreSQL WAL Archiving and Backup Manager
# Supports archiving to S3, GCS, or local filesystem
# Usage: ./wal-archiver.sh [start|stop|status|archive-to-s3|archive-to-gcs|restore-from-s3]

NAMESPACE="universal-ai"
POSTGRES_POD="postgres-0"
WAL_ARCHIVE_DIR="/mnt/wal_archive"
LOG_FILE="/var/log/wal-archiver.log"
S3_BUCKET="${S3_BUCKET:-universal-ai-backups}"
S3_PREFIX="${S3_PREFIX:-wal-archive}"
GCS_BUCKET="${GCS_BUCKET:-universal-ai-backups}"

log() {
  echo "[$(date +'%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_FILE"
}

error() {
  echo "[ERROR] $*" | tee -a "$LOG_FILE"
  exit 1
}

# Function: Archive WAL files to S3
archive_wal_to_s3() {
  log "Starting WAL archiving to S3: s3://$S3_BUCKET/$S3_PREFIX"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    bash -c "
      apt-get update && apt-get install -y awscli
      
      # Configure AWS credentials
      export AWS_ACCESS_KEY_ID='${AWS_ACCESS_KEY_ID}'
      export AWS_SECRET_ACCESS_KEY='${AWS_SECRET_ACCESS_KEY}'
      export AWS_DEFAULT_REGION='${AWS_REGION:-us-east-1}'
      
      # Sync WAL files to S3
      aws s3 sync $WAL_ARCHIVE_DIR s3://$S3_BUCKET/$S3_PREFIX/ \
        --delete \
        --sse AES256 \
        --storage-class GLACIER
    " || error "S3 archiving failed"
  
  log "WAL archiving to S3 completed"
}

# Function: Archive WAL files to GCS
archive_wal_to_gcs() {
  log "Starting WAL archiving to GCS: gs://$GCS_BUCKET"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    bash -c "
      apt-get update && apt-get install -y google-cloud-sdk
      
      # Configure GCS credentials
      echo '${GCS_SERVICE_ACCOUNT}' | gcloud auth activate-service-account --key-file=-
      
      # Sync WAL files to GCS
      gsutil -m rsync -d -r $WAL_ARCHIVE_DIR gs://$GCS_BUCKET/wal-archive/
    " || error "GCS archiving failed"
  
  log "WAL archiving to GCS completed"
}

# Function: Setup continuous WAL archiving with systemd timer
setup_wal_archiver_daemon() {
  log "Setting up WAL archiver daemon"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    bash -c "
      # Create systemd service for WAL archiving
      cat > /etc/systemd/system/pg-wal-archiver.service <<'SYSTEMD'
[Unit]
Description=PostgreSQL WAL Archiver
After=postgresql.service

[Service]
Type=simple
User=postgres
ExecStart=/usr/local/bin/wal-archive-daemon.sh
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
SYSTEMD
      
      # Create archiver daemon script
      cat > /usr/local/bin/wal-archive-daemon.sh <<'SCRIPT'
#!/bin/bash
while true; do
  # Check for new WAL files and archive
  find $WAL_ARCHIVE_DIR -type f -name '*.gz' -mtime +0 | while read f; do
    aws s3 cp \"\$f\" s3://$S3_BUCKET/$S3_PREFIX/
  done
  sleep 300  # Run every 5 minutes
done
SCRIPT
      
      chmod +x /usr/local/bin/wal-archive-daemon.sh
      systemctl daemon-reload
      systemctl enable pg-wal-archiver.service
      systemctl start pg-wal-archiver.service
    " || error "Daemon setup failed"
  
  log "WAL archiver daemon started"
}

# Function: Verify WAL archiving status
check_wal_archiving_status() {
  log "Checking WAL archiving status"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT 
        archived_count,
        last_archived_wal,
        last_archived_time,
        failed_count,
        last_failed_wal,
        last_failed_time,
        stats_reset
      FROM pg_stat_archiver;
    "
}

# Function: Get WAL file count
count_wal_files() {
  log "Counting WAL files"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    bash -c "
      local_files=\$(ls -1 $WAL_ARCHIVE_DIR | wc -l)
      total_size=\$(du -sh $WAL_ARCHIVE_DIR | cut -f1)
      echo \"Local WAL files: \$local_files\"
      echo \"Total size: \$total_size\"
    "
}

# Function: Restore from S3 backup
restore_from_s3() {
  local target_time="$1"
  
  if [[ -z "$target_time" ]]; then
    error "Usage: $0 restore-from-s3 <target_time> (YYYY-MM-DD HH:MM:SS)"
  fi
  
  log "Starting restore from S3 to target time: $target_time"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    bash -c "
      export AWS_ACCESS_KEY_ID='${AWS_ACCESS_KEY_ID}'
      export AWS_SECRET_ACCESS_KEY='${AWS_SECRET_ACCESS_KEY}'
      
      # Download base backup from S3
      aws s3 cp s3://$S3_BUCKET/$S3_PREFIX/backup_base.tar.gz /tmp/
      tar xzf /tmp/backup_base.tar.gz -C /var/lib/postgresql/
      
      # Download WAL files
      aws s3 sync s3://$S3_BUCKET/$S3_PREFIX/wal/ /mnt/wal_archive/
      
      # Create recovery.conf
      cat > /var/lib/postgresql/data/recovery.conf <<EOF
restore_command = 'cp /mnt/wal_archive/%f %p'
recovery_target_time = '$target_time'
recovery_target_timeline = 'latest'
EOF
    " || error "Restore from S3 failed"
  
  log "Restore from S3 completed. Database will recover on next startup"
}

# Function: Monitor replication lag
monitor_replication_lag() {
  log "Monitoring replication lag"
  
  while true; do
    kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
      psql -U postgres -d universal_ai -c "
        SELECT 
          client_addr,
          state,
          write_lag,
          flush_lag,
          replay_lag
        FROM pg_stat_replication
        ORDER BY write_lag DESC;
      "
    
    sleep 10
  done
}

# Function: Create named recovery point
create_recovery_point() {
  local name="$1"
  
  if [[ -z "$name" ]]; then
    error "Usage: $0 create-recovery-point <name>"
  fi
  
  log "Creating recovery point: $name"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT pg_create_restore_point('$name');
    " || error "Failed to create recovery point"
  
  log "Recovery point created: $name"
}

# Function: Cleanup old WAL files
cleanup_old_wal() {
  local retention_days="${1:-30}"
  
  log "Cleaning up WAL files older than $retention_days days"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    bash -c "
      find $WAL_ARCHIVE_DIR -type f -mtime +$retention_days -delete
      echo \"Cleanup completed. Remaining files:\"
      ls -1 $WAL_ARCHIVE_DIR | wc -l
    "
}

# Main
case "${1:-help}" in
  start)
    setup_wal_archiver_daemon
    ;;
  status)
    check_wal_archiving_status
    count_wal_files
    ;;
  archive-to-s3)
    archive_wal_to_s3
    ;;
  archive-to-gcs)
    archive_wal_to_gcs
    ;;
  restore-from-s3)
    restore_from_s3 "$2"
    ;;
  monitor-replication)
    monitor_replication_lag
    ;;
  create-recovery-point)
    create_recovery_point "$2"
    ;;
  cleanup)
    cleanup_old_wal "$2"
    ;;
  *)
    cat <<EOF
PostgreSQL WAL Archiving and Recovery Utility

Usage: $0 <command> [args]

Commands:
  start                    Start WAL archiving daemon
  status                   Show WAL archiving status
  archive-to-s3            Archive WAL files to S3
  archive-to-gcs           Archive WAL files to GCS
  restore-from-s3 <time>   Restore from S3 backup (YYYY-MM-DD HH:MM:SS)
  monitor-replication      Monitor replication lag (continuous)
  create-recovery-point    Create named recovery point
  cleanup [days]           Remove WAL files older than N days (default: 30)

Environment Variables:
  AWS_ACCESS_KEY_ID       AWS access key (for S3)
  AWS_SECRET_ACCESS_KEY   AWS secret key (for S3)
  AWS_REGION              AWS region (default: us-east-1)
  S3_BUCKET               S3 bucket name (default: universal-ai-backups)
  S3_PREFIX               S3 prefix (default: wal-archive)
  GCS_BUCKET              GCS bucket name (default: universal-ai-backups)
  GCS_SERVICE_ACCOUNT     GCS service account JSON (for GCS)

Examples:
  $0 start
  $0 archive-to-s3
  $0 restore-from-s3 '2025-05-02 15:30:00'
  $0 cleanup 30
EOF
    ;;
esac
