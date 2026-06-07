# Cache Invalidation Strategy

## Hierarchy
1. **L1 Cache (Exact Prompt Match)**: Redis key-value. 
2. **L2 Cache (Semantic Match)**: Vector DB search (threshold > 0.95 cosine similarity).

## Invalidation Strategies

### Tenant-Scoped Invalidation
- **Trigger**: User deletes a repository or revokes access.
- **Mechanism**: All cache keys are strictly prefixed with `tenant_id:`. A background worker executes a `SCAN` and `DEL` for L1, and a batch delete by metadata in L2.

### Semantic Drift Protection
- **Trigger**: The codebase changes.
- **Execution**: The VS Code extension emits a `REPO_MODIFIED` webhook.
- **Action**: Invalidate all L2 embeddings associated with the specific file paths modified.

### Cache Poisoning Protection
- **Attack Vector**: User injects malicious context to permanently cache a bad response.
- **Mitigation**: 
  - Cache writes are strictly tenant-isolated. Tenant A cannot poison Tenant B.
  - TTL (Time To Live) is strictly enforced (e.g., 7 days) to ensure natural decay of potentially degraded answers.