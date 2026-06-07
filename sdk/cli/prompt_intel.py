import click
import os
import subprocess

@click.group()
def cli():
    """Prompt Intelligence Enterprise Platform CLI."""
    pass

@cli.command()
@click.option('--name', prompt='Project Name', help='The name of your new prompt routing project.')
def init(name: str):
    """Scaffolds a new Golden Path prompt routing project in < 5 minutes."""
    click.echo(f"Initializing Prompt Intelligence workspace: {name}...")
    
    # 1. Create directory
    os.makedirs(name, exist_ok=True)
    
    # 2. Write docker-compose.quickstart.yml
    quickstart_yml = f"""
version: '3.8'
services:
  router:
    image: prompt-intel-router:latest
    ports:
      - "8000:8000"
    environment:
      - API_KEY=dev_key_123
      - LOG_LEVEL=INFO
"""
    with open(os.path.join(name, 'docker-compose.yml'), 'w') as f:
        f.write(quickstart_yml)
        
    click.echo("Created docker-compose.yml (Local infrastructure template)")
    
    # 3. Provide immediate next steps
    click.echo("\nProject initialized! Time-to-first-value begins now.")
    click.echo("Run the following commands to get started:")
    click.echo(f"  cd {name}")
    click.echo("  docker-compose up -d")
    click.echo("  curl -X POST http://localhost:8000/v1/route -H 'Authorization: Bearer dev_key_123' -d '{\"prompt\": \"Hello\"}'")

@cli.command()
def route():
    """Submit a test route to the local cluster."""
    click.echo("Submitting test route...")

if __name__ == '__main__':
    cli()
