import os
import hashlib
import json
from pathlib import Path
import argparse

def generate_provenance(req_file="requirements.txt", output_file="provenance.json"):
    """
    Generates a basic SLSA-like provenance document for dependencies.
    """
    if not os.path.exists(req_file):
        print(f"Error: {req_file} not found")
        return
        
    provenance = {
        "_type": "https://in-toto.io/Statement/v0.1",
        "subject": [
            {
                "name": req_file,
                "digest": {
                    "sha256": hashlib.sha256(Path(req_file).read_bytes()).hexdigest()
                }
            }
        ],
        "predicateType": "https://slsa.dev/provenance/v0.2",
        "predicate": {
            "builder": {
                "id": "https://github.com/Agent_Promte/actions/builder"
            },
            "buildType": "https://github.com/Agent_Promte/actions/buildType",
            "invocation": {
                "configSource": {
                    "uri": "https://github.com/Agent_Promte",
                    "digest": {},
                    "entryPoint": "scripts/dependency_provenance.py"
                }
            },
            "materials": [
                {
                    "uri": "pkg:pypi/requirements.txt",
                    "digest": {
                        "sha256": hashlib.sha256(Path(req_file).read_bytes()).hexdigest()
                    }
                }
            ]
        }
    }
    
    with open(output_file, "w") as f:
        json.dump(provenance, f, indent=2)
        
    print(f"Provenance generated at {output_file}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--requirements", default="requirements.txt")
    parser.add_argument("--output", default="provenance.json")
    args = parser.parse_args()
    
    generate_provenance(args.requirements, args.output)
