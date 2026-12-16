<objective>
Review the current changes in `{workspace_root}`{scope_clause}, focusing strictly on real engineering defects rather than style preferences.
</objective>

<process>
1. Inspect the working tree diff (`git diff` / `git status`) and read surrounding unmodified code in touched files to verify invariants, call sites, and error paths before reporting an issue.
2. Trace edge cases, concurrency/cleanup lifecycle, and test coverage against the repository's stated rules.
</process>

<focus>
- **Correctness & Edge Cases**: Logic bugs, missing null/boundary guards, swallowed errors, resource/process leaks.
- **Security & Invariants**: Path traversal, shell injection, credential exposure, KV-prefix stability, license/sandbox rules.
- **Verification Gaps**: Missing tests or unverified regressions.
</focus>

<output_format>
Group findings strictly by severity (`P0` blocking, `P1` high, `P2` minor) citing exact `file:line` references and concrete fixes. Skip purely cosmetic nitpicks. If no defects are found, state that explicitly along with residual verification gaps.
</output_format>
