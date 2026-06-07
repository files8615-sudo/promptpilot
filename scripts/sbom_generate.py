import os
import subprocess
import json
from datetime import datetime, timezone
import argparse

def generate_sbom(directory=".", output_format="json", output_file="sbom.json"):
    """
    Generates a Software Bill of Materials (SBOM) using pip-licenses or similar tool.
    For this implementation, we will simulate a Python dependency SBOM.
    """
    try:
        # Check if pip-licenses is installed
        subprocess.run(["pip", "show", "pip-licenses"], check=True, capture_output=True)
    except subprocess.CalledProcessError:
        print("Installing pip-licenses for SBOM generation...")
        subprocess.run(["pip", "install", "pip-licenses"], check=True)

    print(f"Generating SBOM for {directory}...")
    cmd = ["pip-licenses", "--format", output_format, "--with-authors", "--with-urls"]
    
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        with open(output_file, "w") as f:
            if output_format == "json":
                # Ensure it's valid JSON
                data = json.loads(result.stdout)
                sbom = {
                    "metadata": {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "tool": "pip-licenses",
                        "project": "Agent_Promte"
                    },
                    "components": data
                }
                json.dump(sbom, f, indent=2)
            else:
                f.write(result.stdout)
        print(f"SBOM successfully generated at {output_file}")
    else:
        print(f"Failed to generate SBOM: {result.stderr}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate SBOM for the project")
    parser.add_argument("--format", choices=["json", "csv", "markdown"], default="json")
    parser.add_argument("--output", default="sbom.json")
    args = parser.add_argument()
    
    generate_sbom(output_format=args.format, output_file=args.output)
