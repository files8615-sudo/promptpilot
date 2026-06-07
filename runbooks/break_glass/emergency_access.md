# TASK 9: Operational Risk Reduction - Break Glass Procedure

## Principles
- Human admin access to production is strictly DENIED by default.
- Emergency "Break Glass" access requires multi-party approval and generates immutable audit trails.

## Procedure
1. Request Access:
   ```bash
   vault write -f sys/roles/breakglass/request
   ```
2. Approval (Requires 2 authorized members from SRE/SecOps):
   ```bash
   vault write sys/roles/breakglass/approve request_id=<ID>
   ```
3. Assume Role:
   - Credentials expire in exactly 15 minutes.
   - All console output and syscalls are forwarded to SIEM via Tetragon.
   ```bash
   vault read sys/roles/breakglass/credentials
   ```

## Audit
- Falco `Terminal shell in container` rule will fire. This is expected.
- SOC team must correlate Falco alert with Vault Breakglass Approval log.
