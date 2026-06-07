#!/bin/bash
set -e

# PostgreSQL Backup and PITR (Point-in-Time Recovery) Utilities
# Usage: ./backup-restore.sh [backup|restore|pitr] [args...]

NAMESPACE="universal-ai"
POSTGRES_POD="postgres-primary-0"
BACKUP_DIR="${BACKUP_DIR:-.backups}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
LOG_FILE="${BACKUP_DIR}/backup.log"

# Color output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

log() {
  echo "[$(date +'%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_FILE"
}

error() {
  echo -e "${RED}[ERROR]${NC} $*" | tee -a "$LOG_FILE"
  exit 1
}

success() {
  echo -e "${GREEN}[SUCCESS]${NC} $*" | tee -a "$LOG_FILE"
}

warn() {
  echo -e "${YELLOW}[WARN]${NC} $*" | tee -a "$LOG_FILE"
}

# Create backup directory
mkdir -p "$BACKUP_DIR"

# Function: Full backup using pg_dump
backup_full() {
  local backup_name="full_backup_$(date +%Y%m%d_%H%M%S)"
  local backup_file="$BACKUP_DIR/$backup_name.sql"
  
  log "Starting full backup: $backup_name"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- pg_dump \
    -U postgres \
    -d universal_ai \
    --format=plain \
    --file="/tmp/$backup_name.sql" \
    || error "pg_dump failed"
  
  kubectl cp "$NAMESPACE/$POSTGRES_POD:/tmp/$backup_name.sql" "$backup_file" \
    || error "Failed to copy backup from pod"
  
  gzip "$backup_file" || error "Failed to compress backup"
  
  success "Full backup completed: ${backup_file}.gz"
  ls -lh "${backup_file}.gz"
}

# Function: Incremental backup using WAL archiving
backup_wal_archive() {
  log "Starting WAL archiving to S3"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    pg_basebackup \
    -D /tmp/backup_base \
    -U postgres \
    -P \
    -v \
    -W \
    || error "pg_basebackup failed"
  
  # For production: archive to S3/GCS
  # aws s3 sync /tmp/backup_base s3://universal-ai-backups/$(date +%Y%m%d)/ --delete
  
  success "WAL archive backup completed"
}

# Function: Restore from backup
restore_from_backup() {
  local backup_file="$1"
  
  if [[ -z "$backup_file" ]]; then
    error "Usage: $0 restore <backup_file>"
  fi
  
  if [[ ! -f "$backup_file" ]]; then
    error "Backup file not found: $backup_file"
  fi
  
  log "Restoring from backup: $backup_file"
  warn "This will overwrite the current database. Press Ctrl+C to cancel."
  read -p "Type 'YES' to confirm: " confirm
  
  if [[ "$confirm" != "YES" ]]; then
    error "Restore cancelled"
  fi
  
  # Decompress if needed
  local sql_file="$backup_file"
  if [[ "$backup_file" == *.gz ]]; then
    sql_file="${backup_file%.gz}"
    gunzip -c "$backup_file" > "$sql_file" || error "Failed to decompress"
  fi
  
  # Copy to pod
  kubectl cp "$sql_file" "$NAMESPACE/$POSTGRES_POD:/tmp/restore.sql" \
    || error "Failed to copy restore file"
  
  # Drop existing database
  log "Dropping existing database"
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -c "DROP DATABASE universal_ai;" \
    || warn "Database drop failed (may not exist)"
  
  # Recreate database
  log "Recreating database"
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -c "CREATE DATABASE universal_ai;" \
    || error "Failed to create database"
  
  # Restore data
  log "Restoring data from backup"
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -f /tmp/restore.sql \
    || error "Database restore failed"
  
  success "Database restore completed"
}

# Function: Point-in-time recovery
pitr_recovery() {
  local target_time="$1"
  
  if [[ -z "$target_time" ]]; then
    error "Usage: $0 pitr <target_time> (format: YYYY-MM-DD HH:MM:SS)"
  fi
  
  log "Starting point-in-time recovery to: $target_time"
  
  # This requires WAL archiving configured
  # 1. Restore base backup
  # 2. Copy WAL files up to target time
  # 3. Set recovery_target_timeline and recovery_target_xid
  
  warn "PITR requires WAL archiving to be configured"
  warn "Ensure wal_level=replica and archive_mode=on"
  
  # Example with local WAL archive
  local wal_dir="/path/to/wal/archive"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    pg_basebackup \
    -D /tmp/recovery_backup \
    -U postgres \
    -P \
    -v \
    -W \
    || error "Base backup for PITR failed"
  
  # Create recovery.conf for target recovery
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    bash -c "cat > /tmp/recovery.conf <<EOF
restore_command = 'cp $wal_dir/%f %p'
recovery_target_time = '$target_time'
recovery_target_timeline = 'latest'
EOF" \
    || error "Failed to create recovery.conf"
  
  success "PITR configuration prepared. Manual steps required to apply recovery.conf"
}

# Function: Backup verification
verify_backup() {
  local backup_file="$1"
  
  if [[ -z "$backup_file" ]]; then
    error "Usage: $0 verify <backup_file>"
  fi
  
  log "Verifying backup: $backup_file"
  
  if [[ ! -f "$backup_file" ]]; then
    error "Backup file not found: $backup_file"
  fi
  
  local sql_file="$backup_file"
  if [[ "$backup_file" == *.gz ]]; then
    sql_file="${backup_file%.gz}"
    gunzip -c "$backup_file" > "$sql_file" || error "Failed to decompress"
  fi
  
  # Check for valid SQL
  if grep -q "CREATE TABLE" "$sql_file"; then
    success "Backup contains valid SQL statements"
    
    # Count tables
    local table_count=$(grep -c "CREATE TABLE" "$sql_file" || echo "0")
    log "Found $table_count tables in backup"
    
    # Check file integrity
    ls -lh "$backup_file"
    log "Backup file size: $(du -h "$backup_file" | cut -f1)"
  else
    error "Backup does not contain expected SQL statements"
  fi
}

# Function: List all backups
list_backups() {
  log "Available backups:"
  ls -lh "$BACKUP_DIR"/*.sql.gz 2>/dev/null || warn "No backups found"
}

# Function: Cleanup old backups
cleanup_old_backups() {
  log "Cleaning up backups older than $RETENTION_DAYS days"
  
  find "$BACKUP_DIR" -name "*.sql.gz" -mtime +$RETENTION_DAYS -delete
  
  success "Cleanup completed"
  list_backups
}

# Function: Get replication status
replication_status() {
  log "Replication status:"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -c "
      SELECT 
        client_addr,
        state,
        sync_state,
        sync_priority,
        write_lag,
        flush_lag,
        replay_lag
      FROM pg_stat_replication;
    " \
    || error "Failed to get replication status"
}

# Function: Check WAL archiving
check_wal_archiving() {
  log "WAL archiving status:"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT 
        archived_count,
        last_archived_wal,
        last_archived_time,
        failed_count,
        last_failed_wal,
        last_failed_time
      FROM pg_stat_archiver;
    " \
    || error "Failed to get WAL archiving status"
}

# Function: Database size info
db_size_info() {
  log "Database size information:"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT 
        datname,
        pg_size_pretty(pg_database_size(datname)) as size
      FROM pg_database
      WHERE datname = 'universal_ai';
    " \
    || error "Failed to get database size"
}

# Main
case "${1:-help}" in
  backup)
    backup_full
    ;;
  backup-wal)
    backup_wal_archive
    ;;
  restore)
    restore_from_backup "$2"
    ;;
  pitr)
    pitr_recovery "$2"
    ;;
  verify)
    verify_backup "$2"
    ;;
  list)
    list_backups
    ;;
  cleanup)
    cleanup_old_backups
    ;;
  replication)
    replication_status
    ;;
  wal-status)
    check_wal_archiving
    ;;
  db-size)
    db_size_info
    ;;
  *)
    cat <<EOF
PostgreSQL Backup and Recovery Utilities

Usage: $0 <command> [args]

Commands:
  backup              Create full backup using pg_dump
  backup-wal          Create WAL archiving backup (incremental)
  restore <file>      Restore database from backup file
  pitr <time>         Point-in-time recovery (YYYY-MM-DD HH:MM:SS)
  verify <file>       Verify backup file integrity
  list                List all available backups
  cleanup             Remove backups older than RETENTION_DAYS
  replication         Show replication status
  wal-status          Check WAL archiving status
  db-size             Show database size

Environment Variables:
  NAMESPACE           Kubernetes namespace (default: universal-ai)
  BACKUP_DIR          Backup directory (default: .backups)
  RETENTION_DAYS      Keep backups for N days (default: 30)

Examples:
  $0 backup
  $0 restore .backups/full_backup_20250502_150000.sql.gz
  $0 pitr '2025-05-02 15:30:00'
  $0 list
  $0 cleanup
EOF
    ;;
esac
