# Citadel — a voice command center over a fleet of coding-agent chats: a Python engine and a browser page
The owner is often on a live voice call with Citadel: stopping or restarting the engine ends that call.

Where this file and the code disagree on a path, command or convention, follow the code and name each mismatch in your reply; `# Rules` binds regardless.

# Vocabulary

- engine: the local server holding the call, the voice's tools and the journal · `citadel/`
- page: the browser window showing the call and the fleet; it starts a call as soon as it opens · `page/`
- `citadel`: the CLI, run from this directory as `uv run citadel {verb}` · `citadel/cli.py`, launcher `bin/citadel`
- tests: the pytest suite and its fake voice adapter · `tests/`

# Rules

## Development

- After a change to the engine or page, restart only with `uv run citadel restart`: it closes the old page windows, opens one new page, and its call carries on the last call's conversation — `citadel stop` then `citadel up` starts a call with no memory of the last.
- Before a restart, run `uv run citadel status`; with a call open, warn the owner with `uv run citadel tell "{what changed}, restarting"` and restart once `uv run citadel log` shows the voice speaking it — the voice speaks it at its next idle moment, and a restart before then drops it.
