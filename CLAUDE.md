# Citadel — a voice command center over a fleet of coding-agent chats: a Python engine and a browser page
The owner is often on a live voice call with Citadel: stopping or restarting the engine cuts that call, and an exam spends the limit it runs on.

Where this file and the code disagree on a path, command or convention, follow the code and name each mismatch in your reply; `# Rules` binds regardless.

# Vocabulary

- engine: the local server holding the call, the voice's tools and the journal · `citadel/`
- page: the browser window showing the call and the fleet; it starts a call as soon as it opens, unless muted · `page/`
- `citadel`: the CLI, run from this directory as `uv run citadel {verb}` · `citadel/cli.py`, launcher `bin/citadel`
- hot reload: `citadel dev`, which takes a checkout's changes live · `citadel/dev.py`
- live checkout: the checkout the owner's engine runs from; the `kept` line of `uv run citadel status` names it once installed
- plugin: gives a Claude Code or Codex chat the `tell_owner` tool · `plugins/citadel/`, listed by `.claude-plugin/marketplace.json`
- tests: the pytest suite and its fake voice adapter · `tests/`
- exams: scripts that call the real voice model on the owner's key and its free limit; pytest runs neither · `tests/exam.py` (what the voice does), `tests/hearing_exam.py` (whether it hears)

# Runtime

## Live engine

- It always runs the newest in-progress code, through the hot reload: once a changed `.py` or `.md` under `citadel/`, or a changed page source, settles, that side's tests run; passed, the engine restarts when nobody has spoken for 30 seconds; failed, the old code stays live until the next change.
- `uv run citadel install`, in place of any start by hand: macOS keeps the engine and hot reload of the checkout it is run in running, from login on; run in another checkout, it moves them there. It restarts the engine.
- `uv run citadel uninstall` undoes that and leaves the engine running; `uv run citadel stop` holds until `up`, `restart` or Citadel.app.
- `uv run citadel restart`: the open page reloads in place and the first call carries on the last one; `stop` then `up` starts the call afresh.
- Logs: `/tmp/citadel/engine.log` and, for the installed hot reload, `/tmp/citadel/dev.log`; `uv run citadel log` follows the journal (words, tool calls, errors), not these files.

## Tests

- Engine: `uv run ruff check citadel tests && uv run pytest -q`; one file: `uv run pytest -q tests/test_{x}.py`.
- Page, in `page/`: `bun test`; one file: `bun test src/{x}.test.js`.
- Whole check, as CI runs it: `make check` (both sides, the page's build, and the plugin's validate and tests; needs `claude`); release check: `git fetch origin main`, then `make release`.
- Done: the full line of each side changed passes, and every exam § Exams names for the change.

# Rules

## The owner's call

- Announce any restart, stop or install under an open call, the hot reload's own restart excepted: `uv run citadel tell "{what changed}, restarting"`, then go on once `uv run citadel tell --status {the id it printed}` says he was told — a restart before that keeps the message and says it afterwards, too late to warn him.
- Run an exam only while `uv run citadel status` shows `call    none open`, and always with `--respect ~/.local/state/citadel/journal`: the exam then refuses to start under an open call, and stops before its next sentence once he opens one.

## Development

- Build in your own worktree, never in the live checkout; the work goes live when it is merged there.
- Run `up`, `restart`, `dev`, `launch` and `install` from another checkout only to move the owner's engine there: each can put it on that checkout's code.

## Exams

- After a change to `citadel/voice.md`, `citadel/voice_tools.md`, a tool or the model adapter: `uv run python tests/exam.py --respect ~/.local/state/citadel/journal`.
- After a change to hearing, the page's microphone, the call's opening or the model adapter: `uv run python tests/hearing_exam.py --runs 3 --respect ~/.local/state/citadel/journal` on a built page (`bun run build` in `page/`), until all three runs in a row pass.
