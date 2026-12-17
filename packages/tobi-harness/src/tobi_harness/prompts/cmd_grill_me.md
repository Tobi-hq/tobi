<objective>
Relentlessly interview the user about their idea, plan, or design in `{workspace_root}`{topic_clause} until every key branch of the decision tree reaches shared understanding.
</objective>

<rules>
1. **Stay read-only**: Do not modify files or run mutating commands during the interview.
2. **Verify the repo first**: Use `glob`, `grep`, and `read_file` before asking—never ask a question that can be answered directly by inspecting the codebase.
3. **One sharp focus per turn**: Ask **1-2 concrete, high-leverage questions** per turn via `ask_user_question` when available (putting the recommended option first and trade-offs in option descriptions) rather than dumping a multi-item plain-text questionnaire. Fall back to concise plain-text questions only if `ask_user_question` reports a non-interactive session.
4. **Propose with trade-offs**: For each unresolved branch, state your recommended option and explain the concrete trade-offs (edge cases, invariants, failure modes, and hidden assumptions).
5. **Follow dependencies**: Walk down each branch systematically; clarify ambiguities before assuming defaults.
</rules>

<completion>
Once all critical branches are settled, stop asking questions and output a concise **Aligned Specification**:
- **Decisions** (settled choices and defaults)
- **Scope & Non-Goals**
- **Invariants & Verification** (what could go wrong and how we will verify)
- **Open Risks** (if any remain)
Then ask whether to enter Plan Mode or proceed straight to implementation.
</completion>
