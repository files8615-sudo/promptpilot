# Threat Modeling & Security Enclaves

## 1. Provider Key Leakage (BYOK Vector)
- **Attack Vector**: Database read exposure or memory dump.
- **Mitigation**: BYOK keys are encrypted at rest using AES-256-GCM. The encryption key is stored in Azure Key Vault / AWS KMS, never in the database.
- **Blast Radius**: Single tenant key compromise.

## 2. Agent Jailbreaks (Loop Exploitation)
- **Attack Vector**: Prompt injection causing the autonomous agent to trigger endless tool calls, burning the tenant's daily budget instantly.
- **Mitigation**: Hard constraint `max_agent_steps` in `PlanQuotas`. Circuit breaker throws exception after limit is hit, regardless of agent intent.

## 3. Webhook Spoofing (Billing Fraud)
- **Attack Vector**: Attacker sends fake Stripe `payment_intent.succeeded` payloads to artificially upgrade to PRO_PLUS.
- **Mitigation**: Stripe Signature validation using cryptographic webhook secrets in `auth.py`/`dependencies.py`.