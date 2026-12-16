Summarize steps {start_step} through {end_step} as a crisp engineering handoff so work can continue seamlessly with a compact context.

Preserve strictly in factual bullet form:
- **Goal & Settled Decisions**: User intent, constraints, and agreed choices.
- **Completed & Verified**: Implemented changes and exact observed test/lint/build outcomes.
- **Key Artifacts**: Exact file paths, symbol names, commands, and `step_id` references if deeper raw logs sit in `ArchiveStore`.
- **Errors & Next Steps**: Unresolved blockers, active failure traces, and immediate next actions.

Omit filler and meta-commentary; do not invent unverified details.{instructions_block}
