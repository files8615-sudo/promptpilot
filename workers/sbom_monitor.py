import subprocess
import json
import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)

class SBOMMonitor:
    """
    Task 7: SBOM Enforcement
    Generates CycloneDX SBOM and runs Grype vulnerability scans.
    """
    @staticmethod
    def generate_sbom(image_name: str) -> Dict[str, Any]:
        """Generate SBOM using Syft."""
        logger.info(f"Generating SBOM for {image_name}")
        result = subprocess.run(
            ["syft", image_name, "-o", "cyclonedx-json"],
            capture_output=True, text=True, check=True
        )
        return json.loads(result.stdout)

    @staticmethod
    def scan_vulnerabilities(image_name: str) -> bool:
        """Scan using Grype and fail on Critical/High."""
        logger.info(f"Scanning {image_name} for vulnerabilities")
        result = subprocess.run(
            ["grype", image_name, "--fail-on", "high", "-o", "json"],
            capture_output=True, text=True
        )
        
        # Grype returns non-zero if vulnerabilities meet the fail-on threshold
        if result.returncode != 0:
            report = json.loads(result.stdout)
            logger.critical("Critical vulnerabilities detected! Halting deployment.")
            for match in report.get("matches", []):
                vuln = match.get("vulnerability", {})
                logger.critical(f"CVE: {vuln.get('id')} - Severity: {vuln.get('severity')}")
            return False
            
        logger.info("SBOM Verification Passed. No critical CVEs.")
        return True

if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: sbom_monitor.py <image_name>")
        sys.exit(1)
        
    image = sys.argv[1]
    SBOMMonitor.generate_sbom(image)
    if not SBOMMonitor.scan_vulnerabilities(image):
        sys.exit(1)
