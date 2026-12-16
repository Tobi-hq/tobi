<task>
Inspect the repository at `{workspace_root}` using `glob`, `read_file`, and `grep` to author or refine a crisp, high-signal `AGENTS.md` (roughly 80-180 lines) for coding agents.
</task>

<discovery>
1. Check whether `AGENTS.md` already exists at the repository root, along with `CLAUDE.md`, `.tobi/rules/`, `README.md`, build manifests (`pyproject.toml`, `package.json`, `Makefile`, `Cargo.toml`, `go.mod`), and CI workflows (`.github/workflows/`).
2. If `AGENTS.md` already exists, read it completely and refine it incrementally—preserve valid project rules and conventions instead of overwriting blindly.
</discovery>

<requirements>
Strictly ground every entry in files you directly read:
1. **Architecture & Entrypoints**: High-level repository layout, languages, package boundaries, and primary entrypoints (omit exhaustive file listings).
2. **Verified Commands**: Exact build, test, lint, and typecheck commands observed in project manifests or CI definitions.
3. **Invariants & Hazards**: Non-obvious architectural constraints, cross-platform rules, naming conventions, and recurring pitfalls.
</requirements>

<guardrails>
- Omit generic engineering advice and unverified guesses.
- After saving, briefly tell the user that updated `AGENTS.md` rules apply to new threads (or via `/reload --apply`).{extra_instructions}
</guardrails>
