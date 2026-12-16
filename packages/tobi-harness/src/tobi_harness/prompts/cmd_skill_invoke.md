<skill_invocation name="{skill_name}">
The user explicitly invoked the `{skill_name}` skill.
1. First call `read_file` on `{skill_path}` to load the full skill instructions (and read any referenced files inside that skill directory if needed).
2. Follow the skill's instructions to fulfill the user's request.{user_args_block}
</skill_invocation>
