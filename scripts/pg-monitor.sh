#!/bin/bash
set -e

# PostgreSQL Performance Monitoring and Diagnostics
# Provides real-time metrics, query analysis, and performance recommendations
# Usage: ./pg-monitor.sh [live|slow-queries|index-analysis|bloat-analysis|connections|report]

NAMESPACE="universal-ai"
POSTGRES_POD="postgres-0"

log() {
  echo "[$(date +'%Y-%m-%d %H:%M:%S')] $*"
}

# Function: Live dashboard (requires watch)
live_dashboard() {
  log "Starting PostgreSQL Live Dashboard (press Ctrl+C to exit)"
  
  watch -n 2 "
    clear
    echo '=== PostgreSQL Live Dashboard ==='
    echo \"Time: \$(date)\"
    echo ''
    
    kubectl exec -n $NAMESPACE $POSTGRES_POD -- psql -U postgres -d universal_ai -x -c \"
      SELECT 
        datname as database,
        numbackends as connections,
        tup_returned as tuples_read,
        tup_fetched as tuples_fetched,
        tup_inserted as rows_inserted,
        tup_updated as rows_updated,
        tup_deleted as rows_deleted,
        last_vacuum,
        last_autovacuum
      FROM pg_stat_database
      WHERE datname = 'universal_ai';
    \"
  "
}

# Function: Find slow queries (requires pg_stat_statements)
analyze_slow_queries() {
  local threshold_ms="${1:-1000}"
  
  log "Finding queries slower than ${threshold_ms}ms"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT 
        query,
        calls,
        total_time::numeric(10, 2) as total_ms,
        (total_time / calls)::numeric(10, 2) as avg_ms,
        (total_time / calls)::numeric(10, 2) as max_time_estimate,
        stddev_time::numeric(10, 2) as stddev_ms,
        rows as rows_returned
      FROM pg_stat_statements
      WHERE mean_time > $threshold_ms
      ORDER BY total_time DESC
      LIMIT 20;
    "
}

# Function: Index usage analysis
analyze_index_usage() {
  log "Analyzing index usage and identifying unused indexes"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      -- Unused indexes
      SELECT 
        schemaname,
        tablename,
        indexname,
        idx_scan as scans,
        idx_tup_read as tuples_read,
        idx_tup_fetch as tuples_fetched,
        pg_size_pretty(pg_relation_size(indexrelname::regclass)) as size
      FROM pg_stat_user_indexes
      WHERE idx_scan = 0
      AND indexrelname NOT LIKE 'pg_toast%'
      ORDER BY pg_relation_size(indexrelname::regclass) DESC;
    "
  
  echo ""
  log "Most used indexes"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT 
        schemaname,
        tablename,
        indexname,
        idx_scan as scans,
        pg_size_pretty(pg_relation_size(indexrelname::regclass)) as size
      FROM pg_stat_user_indexes
      ORDER BY idx_scan DESC
      LIMIT 20;
    "
}

# Function: Table bloat analysis
analyze_table_bloat() {
  log "Analyzing table bloat"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT 
        schemaname,
        tablename,
        pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) as total_size,
        pg_size_pretty(pg_relation_size(schemaname||'.'||tablename)) as table_size,
        round(100 * pg_relation_size(schemaname||'.'||tablename) / 
          pg_total_relation_size(schemaname||'.'||tablename)) as table_ratio,
        n_live_tup as live_rows,
        n_dead_tup as dead_rows,
        round(100 * n_dead_tup / NULLIF(n_live_tup + n_dead_tup, 0)) as dead_ratio
      FROM pg_stat_user_tables
      WHERE n_dead_tup > 1000
      ORDER BY n_dead_tup DESC
      LIMIT 20;
    "
}

# Function: Connection analysis
analyze_connections() {
  log "Current database connections"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -c "
      SELECT 
        datname as database,
        usename as user,
        application_name,
        client_addr,
        state,
        query_start,
        state_change,
        query
      FROM pg_stat_activity
      WHERE datname = 'universal_ai'
      ORDER BY query_start;
    "
  
  echo ""
  log "Connection summary"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -c "
      SELECT 
        datname as database,
        count(*) as total_connections,
        count(*) FILTER (WHERE state = 'active') as active,
        count(*) FILTER (WHERE state = 'idle') as idle,
        count(*) FILTER (WHERE state = 'idle in transaction') as idle_in_transaction,
        max(EXTRACT(EPOCH FROM (now() - query_start))) as longest_query_sec
      FROM pg_stat_activity
      GROUP BY datname;
    "
}

# Function: Lock analysis
analyze_locks() {
  log "Analyzing active locks"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT 
        pid,
        usename,
        pg_blocking_pids(pid) as blocked_by,
        query,
        state
      FROM pg_stat_activity
      WHERE pg_blocking_pids(pid)::text != '{}';
    "
}

# Function: Cache hit ratio
analyze_cache_hit() {
  log "Cache hit ratio analysis"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT 
        datname as database,
        sum(heap_blks_read) as disk_reads,
        sum(heap_blks_hit) as memory_hits,
        sum(heap_blks_hit) / (sum(heap_blks_hit) + sum(heap_blks_read)) as cache_hit_ratio
      FROM pg_statio_user_tables
      GROUP BY datname;
    "
  
  echo ""
  log "Index cache hit ratio"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT 
        schemaname,
        tablename,
        indexname,
        idx_blks_hit as memory_hits,
        idx_blks_read as disk_reads,
        round(100.0 * idx_blks_hit / (idx_blks_hit + idx_blks_read), 2) as cache_hit_ratio
      FROM pg_statio_user_indexes
      WHERE idx_blks_read > 0
      ORDER BY cache_hit_ratio;
    "
}

# Function: Table size report
table_size_report() {
  log "Table size report"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -d universal_ai -c "
      SELECT 
        schemaname,
        tablename,
        pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) as total_size,
        pg_size_pretty(pg_relation_size(schemaname||'.'||tablename)) as table_size,
        pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename) - 
          pg_relation_size(schemaname||'.'||tablename)) as indexes_size,
        n_live_tup as live_rows
      FROM pg_stat_user_tables
      ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC
      LIMIT 30;
    "
}

# Function: Replication status
replication_status() {
  log "Replication status"
  
  kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
    psql -U postgres -c "
      SELECT 
        client_addr,
        client_port,
        state,
        sync_state,
        sync_priority,
        write_lag,
        flush_lag,
        replay_lag,
        backend_xmin
      FROM pg_stat_replication;
    "
}

# Function: Generate comprehensive report
generate_report() {
  local report_file="pg-report-$(date +%Y%m%d_%H%M%S).txt"
  
  log "Generating comprehensive PostgreSQL report: $report_file"
  
  {
    echo "PostgreSQL Performance Report"
    echo "Generated: $(date)"
    echo "================================"
    echo ""
    
    echo "=== SERVER UPTIME ==="
    kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
      psql -U postgres -c "SELECT now() - pg_postmaster_start_time() as uptime;"
    echo ""
    
    echo "=== DATABASE SIZE ==="
    kubectl exec -n "$NAMESPACE" "$POSTGRES_POD" -- \
      psql -U postgres -c "SELECT datname, pg_size_pretty(pg_database_size(datname)) FROM pg_database WHERE datname = 'universal_ai';"
    echo ""
    
    echo "=== SLOW QUERIES (> 1000ms) ==="
    analyze_slow_queries
    echo ""
    
    echo "=== UNUSED INDEXES ==="
    analyze_index_usage
    echo ""
    
    echo "=== TABLE BLOAT ==="
    analyze_table_bloat
    echo ""
    
    echo "=== CONNECTION ANALYSIS ==="
    analyze_connections
    echo ""
    
    echo "=== CACHE HIT RATIO ==="
    analyze_cache_hit
    echo ""
    
  } | tee "$report_file"
  
  log "Report saved to: $report_file"
}

# Main
case "${1:-help}" in
  live)
    live_dashboard
    ;;
  slow-queries)
    analyze_slow_queries "${2:-1000}"
    ;;
  index-analysis)
    analyze_index_usage
    ;;
  bloat-analysis)
    analyze_table_bloat
    ;;
  connections)
    analyze_connections
    ;;
  locks)
    analyze_locks
    ;;
  cache)
    analyze_cache_hit
    ;;
  tables)
    table_size_report
    ;;
  replication)
    replication_status
    ;;
  report)
    generate_report
    ;;
  *)
    cat <<EOF
PostgreSQL Performance Monitoring and Diagnostics

Usage: $0 <command> [args]

Commands:
  live                Live dashboard (requires watch)
  slow-queries [ms]   Find slow queries (default threshold: 1000ms)
  index-analysis      Analyze index usage (unused, most used)
  bloat-analysis      Find tables with high bloat ratio
  connections         Analyze active connections
  locks               Find query locks and blocking
  cache               Analyze cache hit ratios
  tables              Show table sizes
  replication         Show replication status
  report              Generate comprehensive performance report

Examples:
  $0 slow-queries 500
  $0 index-analysis
  $0 report
  $0 live
EOF
    ;;
esac
