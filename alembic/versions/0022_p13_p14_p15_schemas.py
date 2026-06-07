"""P13 P14 P15 Schemas

Revision ID: 0022_p13p14p15
Revises: 0021_add_api_key_to_users
Create Date: 2026-05-27 19:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0022_p13p14p15'
down_revision = '0021_add_api_key_to_users'
branch_labels = None
depends_on = None

def upgrade() -> None:
    # P13
    op.create_table('provider_health_snapshots',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('provider_id', sa.String(length=255), nullable=False),
        sa.Column('status', sa.String(length=255), nullable=False),
        sa.Column('latency_p95', sa.Float(), nullable=True),
        sa.Column('error_rate', sa.Float(), nullable=True),
        sa.Column('recorded_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index('ix_prov_health_prov', 'provider_health_snapshots', ['provider_id'])

    op.create_table('cache_hit_analytics',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('org_id', sa.String(length=255), nullable=False),
        sa.Column('tokens_saved', sa.Integer(), nullable=False),
        sa.Column('cost_saved_usd', sa.Numeric(precision=10, scale=4), nullable=False),
        sa.Column('recorded_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index('ix_cache_hit_org', 'cache_hit_analytics', ['org_id'])

    op.create_table('escalation_traces',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('org_id', sa.String(length=255), nullable=False),
        sa.Column('request_id', sa.String(length=255), nullable=False),
        sa.Column('escalated_to', sa.String(length=255), nullable=False),
        sa.Column('reason', sa.String(length=255), nullable=False),
        sa.Column('avoided', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('recorded_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index('ix_esc_traces_org', 'escalation_traces', ['org_id'])

    op.create_table('security_anomalies',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('org_id', sa.String(length=255), nullable=False),
        sa.Column('severity', sa.String(length=50), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('recorded_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index('ix_sec_anom_org', 'security_anomalies', ['org_id'])

    op.create_table('routing_decisions_log',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('org_id', sa.String(length=255), nullable=False),
        sa.Column('provider_id', sa.String(length=255), nullable=False),
        sa.Column('model_id', sa.String(length=255), nullable=False),
        sa.Column('cost_usd', sa.Numeric(precision=10, scale=4), nullable=False),
        sa.Column('recorded_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index('ix_rout_dec_log_org', 'routing_decisions_log', ['org_id'])

    op.create_table('org_usage_analytics',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('org_id', sa.String(length=255), nullable=False),
        sa.Column('date', sa.Date(), nullable=False),
        sa.Column('total_requests', sa.Integer(), nullable=False),
        sa.Column('total_cost_usd', sa.Numeric(precision=10, scale=4), nullable=False),
        sa.Column('recorded_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index('ix_org_usage_org', 'org_usage_analytics', ['org_id'])

    # P14
    op.create_table('org_budget_caps',
        sa.Column('org_id', sa.String(length=255), primary_key=True),
        sa.Column('monthly_cap_usd', sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column('daily_cap_usd', sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column('prepaid_credits_usd', sa.Numeric(precision=10, scale=2), nullable=True, server_default='0.00'),
        sa.Column('throttle_at_pct', sa.Float(), nullable=False, server_default='0.80'),
        sa.Column('hard_stop_at_pct', sa.Float(), nullable=False, server_default='1.00'),
        sa.Column('auto_throttle_enabled', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('notify_at_pct', sa.String(length=255), nullable=True), # e.g. "50,80,95"
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )

    op.create_table('org_spend_tracking',
        sa.Column('org_id', sa.String(length=255), primary_key=True),
        sa.Column('billing_period', sa.String(length=7), primary_key=True), # YYYY-MM
        sa.Column('spend_usd', sa.Numeric(precision=14, scale=4), nullable=False, server_default='0.0000'),
        sa.Column('request_count', sa.BigInteger(), nullable=False, server_default='0'),
    )

    op.create_table('budget_alerts',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('org_id', sa.String(length=255), nullable=False),
        sa.Column('alert_type', sa.String(length=50), nullable=False),
        sa.Column('threshold_pct', sa.Float(), nullable=False),
        sa.Column('spend_at_alert', sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column('sent_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('delivered', sa.Boolean(), nullable=False, server_default='false'),
    )
    op.create_index('ix_budg_alerts_org', 'budget_alerts', ['org_id'])

    op.create_table('provider_reconciliations',
        sa.Column('provider_id', sa.String(length=255), primary_key=True),
        sa.Column('billing_period', sa.String(length=7), primary_key=True), # YYYY-MM
        sa.Column('platform_cost_usd', sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column('provider_cost_usd', sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column('delta_usd', sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column('status', sa.String(length=50), nullable=False), # pending, reconciled, discrepancy
    )

    op.create_table('spend_forecasts',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('org_id', sa.String(length=255), nullable=False),
        sa.Column('forecast_period', sa.String(length=7), nullable=False),
        sa.Column('predicted_spend_usd', sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column('confidence_low', sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column('confidence_high', sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column('will_exceed_cap', sa.Boolean(), nullable=False),
        sa.Column('days_until_cap', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index('ix_spend_fore_org', 'spend_forecasts', ['org_id'])

    # P15
    op.create_table('telemetry_batches',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('batch_id', sa.String(length=36), nullable=False),
        sa.Column('tenant_id', sa.String(length=255), nullable=True),
        sa.Column('org_id', sa.String(length=255), nullable=True),
        sa.Column('event_type', sa.String(length=255), nullable=False),
        sa.Column('event_payload', JSONB, nullable=False),
        sa.Column('collected_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('exported_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_telem_batch_id', 'telemetry_batches', ['batch_id'])

    op.create_table('routing_outcomes_dataset',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('request_id', sa.String(length=255), nullable=False),
        sa.Column('tenant_id', sa.String(length=255), nullable=True),
        sa.Column('org_id', sa.String(length=255), nullable=True),
        sa.Column('routed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('provider_id', sa.String(length=255), nullable=False),
        sa.Column('model_id', sa.String(length=255), nullable=False),
        sa.Column('routing_mode', sa.String(length=50), nullable=False),
        sa.Column('eqs_score_pre', sa.Float(), nullable=True),
        sa.Column('eqs_score_post', sa.Float(), nullable=True),
        sa.Column('latency_ms', sa.Integer(), nullable=True),
        sa.Column('tokens_in', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('tokens_out', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('cost_usd', sa.Numeric(precision=10, scale=6), nullable=False, server_default='0.000000'),
        sa.Column('cache_hit', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('escalated', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('error_code', sa.String(length=255), nullable=True),
        sa.Column('retry_count', sa.Integer(), nullable=False, server_default='0'),
    )
    op.create_index('ix_rout_out_org', 'routing_outcomes_dataset', ['org_id'])

    op.create_table('anomaly_clusters',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('cluster_id', sa.String(length=255), nullable=False),
        sa.Column('tenant_id', sa.String(length=255), nullable=True),
        sa.Column('detected_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('cluster_type', sa.String(length=255), nullable=False),
        sa.Column('centroid', JSONB, nullable=False),
        sa.Column('member_count', sa.Integer(), nullable=False),
        sa.Column('anomaly_score', sa.Float(), nullable=False),
        sa.Column('resolved', sa.Boolean(), nullable=False, server_default='false'),
    )
    op.create_index('ix_anom_clust_tenant', 'anomaly_clusters', ['tenant_id'])

    op.create_table('provider_failure_predictions',
        sa.Column('id', sa.String(length=36), primary_key=True),
        sa.Column('provider_id', sa.String(length=255), nullable=False),
        sa.Column('predicted_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('failure_probability', sa.Float(), nullable=False),
        sa.Column('prediction_horizon_min', sa.Integer(), nullable=False),
        sa.Column('model_version', sa.String(length=255), nullable=False),
        sa.Column('actual_failed', sa.Boolean(), nullable=True),
    )
    op.create_index('ix_prov_fail_prov', 'provider_failure_predictions', ['provider_id'])

def downgrade() -> None:
    op.drop_table('provider_failure_predictions')
    op.drop_table('anomaly_clusters')
    op.drop_table('routing_outcomes_dataset')
    op.drop_table('telemetry_batches')
    op.drop_table('spend_forecasts')
    op.drop_table('provider_reconciliations')
    op.drop_table('budget_alerts')
    op.drop_table('org_spend_tracking')
    op.drop_table('org_budget_caps')
    op.drop_table('org_usage_analytics')
    op.drop_table('routing_decisions_log')
    op.drop_table('security_anomalies')
    op.drop_table('escalation_traces')
    op.drop_table('cache_hit_analytics')
    op.drop_table('provider_health_snapshots')
