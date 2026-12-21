# Citadel

## What Citadel is

A voice command center for a fleet of coding-agent chats. One realtime voice
model hears the owner, speaks, and itself lists, reads, starts and sends to
chats with its own tools. The model is reached through an adapter; Citadel ships
one, Google Gemini Live (through Pipecat). There is no second model between the
voice and the chats.

A local engine journals everything it hears, says and does. A page in the
browser shows the call word by word, every tool call with its full text, and the
fleet as a living scene with sound.

## Requirements

- `uv`, `bun`, and `pfm` on PATH (the chat layer).
- An API key for the voice adapter; each adapter names its key. For the Gemini
  adapter (a Google AI Studio key): the environment variable `GEMINI_API_KEY`,
  else the file in `CITADEL_KEY_FILE`, else `{state}/{adapter name}.key`, so
  `{state}/gemini.key`. The file holds the bare key or a line `API_KEY=...`.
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

- Opening the page starts a call at once; there is no button. If the browser
  blocks sound, the page says "Click anywhere to hear Citadel".
- The page shows only the open call; earlier calls are under Past calls.
- The text box types to the voice.
- A click on a tower holds that chat ("this chat").
- Space plays or pauses a replay.
- Past calls replays any earlier call: words and deeds only, no audio is
  recorded.
- The voice panel lists every voice the model offers; clicking one plays a short
  sample of it, made on first click and then kept on disk under
  `{state}/voices/{adapter}/`.
- The Limit button opens the limit meter (see The limit meter).

## What the voice can do

Besides listing, reading and sending to chats, the voice can start a new chat on
this machine: a name, a folder (a path or another chat's folder; with neither,
the chat he points at on the page) and a first prompt. With no folder at all it
asks which folder, because a chat in an untrusted folder stops at "Trust this
folder?", and it says so when a new chat waits on such a question.

## Settings

Environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `CITADEL_PORT` | `4711` | Engine port |
| `CITADEL_ADAPTER` | `gemini` | Voice model adapter |
| `CITADEL_MODEL` | `models/gemini-4-live` | Voice model |
| `CITADEL_VOICE` | `Charon` | Voice |
| `CITADEL_STATE` | `~/.local/state/citadel` | State directory |
| `CITADEL_KEY_FILE` | `{state}/{adapter}.key` | Key file |
| `CITADEL_PFM` | `pfm` | Chat layer command |
| `CITADEL_FLEET_SECONDS` | `3` | Rest between fleet listings |
| `CITADEL_READ_CAP` | `20000` | Characters of any tool answer handed to the voice |
| `CITADEL_WINDOW_TOKENS` | Google's default | The model's compression trigger |
| `CITADEL_SILENCE_MS` | `600` | Silence that ends his turn |
| `CITADEL_WAKE_HISTORY` | off | `1` lets a call start with past calls (storylines, the last call's closing turns); by default every call starts fresh |
| `CITADEL_WAKE_CHARS` | `24000` | Characters of the starting memory |
| `CITADEL_THINKING` | unset | Gemini thinking level, passed through |
| `CITADEL_TRANSCRIPTS` | `~/.claude/projects:~/.cc/*/projects` | Where chat transcripts are found to measure a chat's work |
| `CITADEL_VOCABULARY` | on | `0` sends no chat, machine or role names to bias transcription |
| `CITADEL_TEXT_IDLE` | `120` | Seconds before an idle typed call closes |
| `CITADEL_LOG_LEVEL` | | Log verbosity |

Model, voice and adapter can also be changed from the page. A voice change
applies at once; a model change during a call applies from the next call.

## The limit meter

The engine tracks the voice model's published limits (for Gemini: tokens a
minute, requests a day) from the usage the model reports, and shows what is
used, what is left, and when it comes back. `citadel status` prints the same
line, and the voice answers "how much is left" with its `limit` tool. When the
provider refuses for a limit, the meter learns the real line from the refusal.

## Memory

The voice keeps a ledger on disk: standing orders, notes, and one storyline per
chat with its gist, what was sent and what is unheard. Every call starts fresh:
the voice is given only the owner's standing orders and the live chat list, and
past calls stay reachable through `recall`. With `CITADEL_WAKE_HISTORY=1` the
old behaviour returns: the starting memory (the "wake") carries storylines, and
when the model's window slides, a fresh wake is given again.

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

## Writing a voice adapter

An adapter is a Python class subclassing `citadel.adapter.Adapter`, registered
as an entry point in the group `citadel.adapters` of the installing package
(Citadel's own: `gemini = "citadel.adapter.gemini:Gemini"` in its pyproject). It
describes its models (with their limits), its voices and its key variable, and
builds the Pipecat service; it also parses refusals and usage, runs `check`,
and makes voice samples. Select it with `CITADEL_ADAPTER` or the page's
settings. The tests ship a fake adapter as an example.

## Develop

- Python tests: `uv run pytest -q`
- Page: `cd page && bun test && bun run build`
- `page/?fixture=1` shows an invented demo call built by `uv run python
  page/fixtures/make.py`.
