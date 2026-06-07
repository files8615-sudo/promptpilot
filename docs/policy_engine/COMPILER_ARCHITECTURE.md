# Compiler Architecture

This document describes the compilation pipeline of the Enterprise Policy Engine. The pipeline is responsible for parsing raw DSL files into optimized Abstract Syntax Trees (ASTs).

## Compilation Pipeline

```mermaid
graph TD
    A[Raw DSL String] -->|Lark Parser| B[Parse Tree (CST)]
    B -->|PolicyTransformer| C[Raw AST]
    C -->|DependencyResolver| D[Conflict Detection]
    D -->|Optimizer| E[Optimized AST]
    E --> F[Cryptographic Signer]
```

### 1. Lexing and Parsing
We use the `lark` parsing toolkit. The grammar is defined in `policy_engine/dsl/grammar.lark` using EBNF notation. The parser generates a Concrete Syntax Tree (CST).

### 2. AST Transformation
The `PolicyTransformer` in `policy_engine/compiler/ast.py` walks the CST and translates it into a semantic `PolicyAST` data class. This abstracts away syntax tokens and leaves only logical operations (`and`, `or`, `==`, `in`).

### 3. Dependency Resolution & Conflict Detection
The `DependencyResolver` (`resolver.py`) acts as the static analysis phase.
It performs:
- **Conflict Detection:** Identifies logical contradictions (e.g., identical expressions yielding both `allow` and `deny`).
- **Cycle Detection:** Ensures there are no infinite loops if policies reference one another (future extension).

### 4. Cryptographic Signing
Once the AST is validated and optimized, the JSON representation of the AST is cryptographically signed using Ed25519 (`crypto/signer.py`). The runtime engine will *only* execute signed ASTs to prevent tampering on disk or in the database.
