[Goal Mode Check] You stopped without emitting `[GOAL_COMPLETE]` or `[GOAL_BLOCKED]`.

Review the user's original goal and your observed tool outputs so far:
- If any requirement, edge case, or real verification run (tests/lint/typecheck/build) is incomplete or unverified, continue calling tools right now until everything is complete and verified.
- If every requirement is genuinely implemented and verified, give a concise final summary and end on its own line with `[GOAL_COMPLETE]`.
- If you are genuinely blocked waiting on user input, credentials, or a hard policy limit, clearly explain the blocker and end on its own line with `[GOAL_BLOCKED]`.
