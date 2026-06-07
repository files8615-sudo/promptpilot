#!/usr/bin/env python3
"""
verify_strategic_links.py: System integrity validator for the Institutional Transformation Blueprint.
Scans all strategic documents, extracts filesystem links, and verifies that they exist.
"""

import os
import re
import sys

BLUEPRINT_DIR = r"c:\Users\omkar\OneDrive\Desktop\Agent_Promte\institutional_transformation"
WORKSPACE_DIR = r"c:\Users\omkar\OneDrive\Desktop\Agent_Promte"

DOCUMENTS = [
    "README.md",
    "1_operational_longevity.md",
    "2_incident_learning.md",
    "3_scale_reputation.md",
    "4_ecosystem_gravity.md",
    "5_enterprise_trust.md",
    "6_survivability_proof.md"
]

def main():
    print("=" * 80)
    print("      ENTERPRISE RUNTIME GOVERNANCE PLATFORM - STRATEGIC LINK VALIDATOR")
    print("=" * 80)
    
    # 1. Check all blueprints exist
    print("[1/3] Verifying strategic blueprint document existence...")
    missing_docs = []
    for doc in DOCUMENTS:
        full_path = os.path.join(BLUEPRINT_DIR, doc)
        if not os.path.exists(full_path):
            print(f"  [ERROR] Missing blueprint: {doc} (expected at {full_path})")
            missing_docs.append(doc)
        else:
            print(f"  [OK] Found: {doc}")
            
    if missing_docs:
        print("\n[ERROR] FAILED: One or more critical blueprints are missing.")
        sys.exit(1)
        
    print("\n[2/3] Analyzing internal links and file references...")
    all_links_valid = True
    link_regex = re.compile(r"file:///([^\s\)\"\'>]+)")
    
    for doc in DOCUMENTS:
        full_path = os.path.join(BLUEPRINT_DIR, doc)
        print(f"\nScanning {doc}:")
        with open(full_path, "r", encoding="utf-8") as f:
            content = f.read()
            
        links = link_regex.findall(content)
        if not links:
            print("  [INFO] No file references found.")
            continue
            
        for raw_link in links:
            # Strip anchors like #L12-L30 or headings
            clean_link = raw_link.split('#')[0]
            # Replace forward slashes with backslashes for local windows system
            normalized_path = os.path.normpath(clean_link)
            
            # The link might be absolute or relative, but let's handle standard formatting
            # e.g., c:\Users\... or C:\Users\...
            if not os.path.isabs(normalized_path):
                # If not absolute, assume relative to WORKSPACE_DIR
                normalized_path = os.path.join(WORKSPACE_DIR, normalized_path)
                
            if os.path.exists(normalized_path):
                print(f"  [OK] Verified reference: {os.path.basename(normalized_path)}")
            else:
                # Let's double check if it is formatted with C:\ or c:\ and adjust drive letter case
                alt_path = normalized_path
                if normalized_path.startswith("c:"):
                    alt_path = "C:" + normalized_path[2:]
                elif normalized_path.startswith("C:"):
                    alt_path = "c:" + normalized_path[2:]
                    
                if os.path.exists(alt_path):
                    print(f"  [OK] Verified reference (drive-case corrected): {os.path.basename(alt_path)}")
                else:
                    print(f"  [ERROR] Broken reference: {raw_link} (Resolved path: {normalized_path})")
                    all_links_valid = False

    print("\n" + "=" * 80)
    if all_links_valid:
        print("  [SUCCESS] INTEGRITY CERTIFIED: All strategic document links are 100% valid.")
        print("=" * 80)
        sys.exit(0)
    else:
        print("  [FAILURE] INTEGRITY FAILURE: Broken references detected. Review logs above.")
        print("=" * 80)
        sys.exit(1)

if __name__ == "__main__":
    main()
