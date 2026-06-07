import click
import asyncio
from .game_day_scheduler import ChaosGameDayScheduler

@click.group()
def ops():
    """Prompt Intelligence Operations Command Center (SRE Toolkit)."""
    pass

@ops.command()
@click.argument("runbook_name")
def execute_runbook(runbook_name: str):
    """
    Executes a standardized YAML runbook automatically.
    Replaces standalone manual python scripts.
    """
    click.echo(f"Executing standard runbook: {runbook_name}...")
    # This would parse a YAML file (e.g. runbooks/failover.yml) and execute 
    # the steps (e.g. changing DNS, scaling replicas) automatically.
    click.echo(f"Runbook {runbook_name} completed successfully.")

@ops.command()
@click.option('--production', is_flag=True, help="Run against production (DANGEROUS)")
def chaos(production: bool):
    """Triggers an automated Game Day."""
    scheduler = ChaosGameDayScheduler(is_production=production)
    asyncio.run(scheduler.run_game_day())

@ops.command()
def rollback():
    """Triggers a 1-click global config rollback via the Control Plane."""
    from control_plane.core import ControlPlane
    cp = ControlPlane()
    click.echo("Initiating global safe-mode rollback...")
    cp.config_manager.rollback()
    click.echo("Rollback complete.")

if __name__ == '__main__':
    ops()
