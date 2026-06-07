# Formal Policy DSL Specification

The Enterprise Policy Engine utilizes a custom, Rego-inspired Domain Specific Language (DSL). It is designed to be highly readable, formally verifiable, and Turing-incomplete to guarantee deterministic evaluation times.

## 1. Syntax Overview

A policy file consists of a `policy` declaration followed by its name, and a block of `conditions`.

```
policy HighRiskExecution {
    require if user.clearance_level >= 4
    deny if request.geo_location in ["NK", "IR", "SY"]
    allow if request.budget_remaining > 10.0 and tenant.tier == "enterprise"
}
```

## 2. Evaluation Semantics

Policies evaluate context (a JSON-like payload of variables). 
The evaluation engine follows these strict deterministic rules:
1. **Deny Overrides:** If *any* `deny` condition evaluates to `true`, the entire policy evaluates to `deny` immediately (Fail-Safe).
2. **Require Enforces:** If *any* `require` condition evaluates to `false`, the entire policy evaluates to `deny`.
3. **Implicit Allow:** If no `deny` matches, and all `require` conditions match, the execution is allowed. The `allow` keyword is syntactic sugar used for readability and does not override a `deny`.

## 3. Data Types and Operators

### Types
- `Number`: Standard floating point or integer.
- `String`: Double-quoted strings.
- `Boolean`: `true` or `false`.
- `Array`: Lists of values `[1, 2, 3]`.

### Operators
- **Relational**: `==`, `!=`, `<`, `<=`, `>`, `>=`
- **Set inclusion**: `in` (e.g., `user.role in ["admin", "auditor"]`)
- **Logical**: `and`, `or`

## 4. Context Resolution

Variables in the DSL (like `user.role` or `request.budget`) map directly to the `context` dictionary injected into the `PolicyEvaluator` at runtime. If a variable path does not exist in the context, it resolves to `null` (which causes relational operators against it to fail safely).
