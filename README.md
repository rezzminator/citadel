# Citadel

## What Citadel is

A voice command center for a fleet of coding-agent chats. One realtime voice
model (Google Gemini Live, through Pipecat) hears the owner, speaks, and itself
lists, reads, starts and sends to chats with its own tools. There is no second model
between the voice and the chats.

A local engine journals everything it hears, says and does. A page in the
browser shows the call word by word, every tool call with its full text, and the
fleet as a living scene with sound.

## Requirements

- `uv`, `bun`, and `pfm` on PATH (the chat layer).
- A Google AI Studio API key, read from the environment variable
  `GEMINI_API_KEY`, or from a key file: `{state}/gemini.key`, or the path in
  `CITADEL_KEY_FILE`. The file holds the bare key or a line `API_KEY=...`.
- State directory: `CITADEL_STATE`, default `~/.local/state/citadel`.

Citadel never writes or logs the key.

## Run

`bin/citadel` (same as `citadel up`) builds the page if needed, starts the
engine in the background on `127.0.0.1:4711`, and opens the page with its
per-run token in the URL.

| Verb | Does |
| --- | --- |
| `up` | Build, start in the background, open the page |
| `serve` | Run the engine in the foreground |
| `ask TEXT` | Type a line; print what the voice answered and did |
| `say TEXT` | Type a line to the voice |
| `tell TEXT` | Have the voice tell the owner something; any chat or script can reach him this way |
| `hangup` | End the current call |
| `status` | Show whether the engine runs |
| `stop` | Stop the engine |
| `log` | Follow the journal |
| `check` | Test tools, key, chat layer and one live session |

In the page:

- Call opens the microphone call.
- The text box types to the voice.
- A click on a tower holds that chat ("this chat").
- Space plays or pauses a replay.
- Past calls replays any earlier call: words and deeds only, no audio is
  recorded.

## Settings

Environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `CITADEL_PORT` | `4711` | Engine port |
| `CITADEL_MODEL` | `models/gemini-4-live` | Voice model |
| `CITADEL_VOICE` | `Charon` | Voice |
| `CITADEL_STATE` | `~/.local/state/citadel` | State directory |
| `CITADEL_KEY_FILE` | `{state}/gemini.key` | Key file |
| `CITADEL_PFM` | `pfm` | Chat layer command |
| `CITADEL_FLEET_SECONDS` | `3` | Rest between fleet listings |
| `CITADEL_READ_CAP` | `6000` | Characters of a chat read handed to the voice |
| `CITADEL_WINDOW_TOKENS` | Google's default | The model's compression trigger |
| `CITADEL_SILENCE_MS` | `600` | Silence that ends his turn |
| `CITADEL_VOCABULARY` | on | `0` sends no chat, machine or role names to bias transcription |
| `CITADEL_TEXT_IDLE` | `120` | Seconds before an idle typed call closes |
| `CITADEL_LOG_LEVEL` | | Log verbosity |

Model and voice can also be changed from the page.

## Memory

The voice keeps a ledger on disk: standing orders, notes, and one storyline per
chat with its gist, what was sent and what is unheard. Every call starts from a
"wake" built from the ledger; when the model's window slides, a fresh wake is
given again.

A storyline's gist is the voice's own words right after it read that chat. No
other model writes summaries. `recall` searches the journal of earlier calls.

## Decisions and reasons

- Tools run inside the engine and are declared blocking. Declared non-blocking,
  the model called a tool twice and answered several times. `watch`, `note` and
  `order` are the exception: non-blocking, their answer waits until the voice is
  idle, so it never speaks over him.
- A send whose arrival the chat layer cannot confirm is reported as unconfirmed,
  never as failed, so the voice does not resend blindly.
- Every `/api` route needs the per-run page token (header `X-Citadel-Key` or
  query `k`), so no other web page can send prompts into chats. The engine
  listens on `127.0.0.1` only.
- Chat text is shown as plain text in the page, because the page holds the token
  that can send.
- Default model is `gemini-4-live`: on the free tier `gemini-live-1` allows 20
  requests a day.

## The chat layer contract

Citadel calls `pfm chat ls --all --json`, `status --json`, `read --json`,
`last`, `call --allow-unsigned`, and `new --name --cwd` on this machine.

Citadel depends on the chat layer; the chat layer does not depend on Citadel and
knows nothing of it. When pfm routes its chat verbs to crosschat, Citadel gets
crosschat underneath with no change. Crosschat's database file is used only as a
signal that something changed.

pfm may link other machines; their chats then appear in the fleet through the
same calls.

## Develop

- Python tests: `uv run pytest -q`
- Page: `cd page && bun test && bun run build`
- `page/?fixture=1` shows an invented demo call built by `uv run python
  page/fixtures/make.py`.
