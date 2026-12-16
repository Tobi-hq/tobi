Review the current changes in `{workspace_root}`{scope_clause}.

Focus strictly on high-signal engineering defects:
1. **Correctness & Edge Cases** — logic errors, unhandled errors, null/boundary bugs, concurrency/cleanup leaks.
2. **Security & Invariants** — path traversal, shell injection, KV-prefix stability, license compliance.
3. **Tests & Verification** — missing test coverage or untested regressions.

Group findings by severity (`P0` blocking, `P1` high, `P2` minor) citing exact `file:line` references, and summarize concrete fixes.
