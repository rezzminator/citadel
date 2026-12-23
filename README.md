# Citadel

## What Citadel is

A voice command center for a fleet of coding-agent chats. One realtime voice
model hears the owner, speaks, and itself lists, reads, starts and sends to
chats with its own tools. The model is reached through an adapter; Citadel ships
one, Google Gemini Live (through Pipecat). There is no second model between the
voice and the chats.

A local engine journals everything it hears, says and does. A page in the
browser shows the call word by word, every tool call with its full text, and the
fleet as one lit cut through the ground, with sound (see The page's picture).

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
| `install` | macOS keeps the engine and the hot reload of this checkout running, from login on; run it in another checkout to move there |
| `uninstall` | Undo `install`; the engine runs on until it is stopped |
| `app` | Install `~/Applications/Citadel.app` (`--dir` picks another folder); Spotlight finds it |
| `launch` | What the app runs: raise the window, or build what changed and restart |
| `ask TEXT` | Type a line; print what the voice answered and did |
| `say TEXT` | Type a line to the voice |
| `tell TEXT` | Have the voice tell the owner something; any chat or script can reach him this way |
| `mcp` | Serve the `tell_owner` tool over MCP on stdin and stdout, for a chat's engine |
| `hangup` | Mute: end the current call and keep it ended |
| `status` | Show whether the engine runs |
| `stop` | Stop the engine; it stays stopped until `up`, the app or a restart |
| `restart` | Stop and start on the code on disk, rebuilding the page: the page reloads and the first new call carries on the last one |
| `dev` | Hot reload: after 10 quiet seconds, changes to the engine or the page that pass their tests go live by a restart, once nobody has spoken for 30 s |
| `log` | Follow the journal |
| `check` | Test tools, key, chat layer and one live session |

In the page:

- Opening the page starts the focused tab's call at once, unless Mute was left
  on. Mute (or `M`) ends the call and keeps it ended across reloads and
  restarts (see Mute and the wake word). If the browser blocks sound, the page
  says "Click anywhere to hear Citadel".
- Tabs are separate conversations, each with its own memory; only the focused
  tab hears the mic and speaks. `Alt+1`…`9` focus a tab, `+` adds one, a
  double-click renames it, `close it` closes it (its calls stay under Past calls).
  What lands for another tab waits under its badge and is spoken when you
  return to it. `/api/ask` takes a `lane` to type into one tab.
  `POST /api/lanes/{id}/reset` starts a tab over: its conversation, memory and
  waiting news are dropped (the memory is set aside under
  `{state}/memory/reset/`), its calls stay under Past calls. Tabs are not
  opened, reset or renamed by voice.
- The page shows only the focused tab's open call; earlier calls are under
  Past calls, by tab.
- The text box types to the voice.
- A click on a chat holds it ("this chat") and opens what is known of it: its
  last answer, what it was asked, what Citadel sent it, whom it wrote with, and
  when it worked; Escape lets go.
- A project keeps its place across a reload; the page remembers it in the
  browser.
- The bars at the foot are every day on record: how many chats worked. Drag
  along them, or press Space to play them, and the whole page shows that moment;
  Now, or Escape, comes back. In a replay the same bar moves through the call.
- Past calls replays any earlier call: words and deeds only, no audio is
  recorded.
- The voice panel lists every voice the model offers; clicking one takes
  it, Hear plays a short sample, made on first click and then kept on disk under
  `{state}/voices/{adapter}/`.
- Limits, under More, opens the limit meter (see The limit meter).

## The page's picture

The page is one cut through the ground. Citadel stands on the high ground, a
shaft runs down under it, and beside the shaft every project is a hall and every
chat a name in its hall. Whatever glows is a light that stands for something,
and the sky is that of your own clock. `?` (also under More, as How to read this
page) says what each light means.

- Left of the tower: whether anything needs you, and which chats, the most
  pressing first. Right of it: what was said last, how the call stands, a
  limit nearly spent and what went wrong.
- The tower is the voice. Its stones part while it speaks and the light between
  them is the live sound; a thin line means it listens; muted, the stones stand
  closed on an ember. The light above the tower is you, as loud as you are
  heard. A click on the tower mutes, wakes or opens a call.
- The strip under a name is when that chat worked: now at the left, two weeks
  ago at the right, the first hours taking the most room. Beside the name stands
  how long its state has lasted.
- A pale strip: it works. Amber: longer than nine in ten turns of its kind. A
  red lamp: it waits for you. A broken crimson lamp: it failed or went quiet. A
  green lamp: it finished and you have not looked. A dim name: it ended, or its
  machine is out of reach.
- Lights travel. Down from the tower: an order or a question to a chat. Up: a
  chat that finished, waits, failed or ended, its way staying lit for a while.
  From name to name: one chat wrote to another. A line sinking through every
  hall: Citadel looks over the whole fleet.
- A chat keeps its seat and a project its hall while others come and go, and
  across a reload.
- Where the browser cannot work the light out (it needs WebGL 2), the same
  picture is painted plainly; with reduced motion asked for, nothing travels and
  the chat it concerns lights up instead.

The days on record come from the journal (`GET /api/history`, the last two
weeks): who worked when, kept from the fleet events the engine writes anyway.
Where the engine did not run, nothing is known, and the page shows a gap.

## Mute and the wake word

- Mute by the button, `M`, `citadel hangup`, or by voice: "mute yourself", "go
  to sleep", "stop listening". The voice says nothing and its session closes.
  "Stop talking" only silences the reply; it keeps listening.
- Muted, no session is open and the microphone is heard only by the engine on
  this machine, which listens for "Citadel". Saying it unmutes; what you say in
  the same breath is answered. The last 1.6 s before the word go to the new call
  with it, and nothing older is kept.
- News that lands while muted waits in its tab. Woken by the word, the voice
  answers you first and tells it after; unmuted by the button, it tells it at
  once.
- A typed line still works while muted: it opens a text call, and the
  microphone stays local.
- `CITADEL_WAKE_WORD` sets the word; `0` turns it off, leaving the button.
  Another word than Citadel is untested.
- The word is spotted by a small sherpa-onnx keyword model, downloaded once at
  engine start into `{state}/models/` from the k2-fsa/sherpa-onnx releases on
  GitHub and checked against a pinned checksum. If it cannot be had, the journal
  says why and only the button unmutes.

## Whether it hears you

- The meter on the open conversation is drawn from what the engine receives, with
  the microphone's name: when it moves with your voice, the whole way works.
  `citadel status` prints the same.
- A microphone that gives no sound, one that roars, a voice that arrives too
  quietly and a voice model that does not react are each named under the meter
  and in the journal (`hearing` events). Nothing is said while you are simply
  not talking.
- The journal keeps the quietest and the loudest level of every minute of a call
  with the microphone's name (`hearing.minute`). Loudest near -60 dB while you
  spoke means your voice never reached that microphone.
- The page uses the input chosen in the Mac's Sound settings and follows a
  change of it. A microphone that ends or falls silent is opened again without a
  click; a session that does not react to you is replaced, and hears your last
  words again. Only one page holds the line; when it goes, another open page
  takes over.
- The browser's automatic gain is off, because it moves the input volume of the
  microphone itself; the engine raises a quiet voice instead.
- Your turn is made on this machine: it starts with your voice, whatever its
  volume, and ends `CITADEL_SILENCE_MS` after your last word, also over a steady
  noise. Other people talking as loudly as you do are taken for you.
- `uv run python tests/hearing_exam.py --port 4811 --runs 3` proves it: a
  headless browser speaks sentences to the real voice model through a page of
  its own, on a port of its own, and breaks its microphone in every way above.
  Each run prints heard, answered, the median time to the answer and its tokens;
  the first failed run is the last. It needs a built page and spends about
  85,000 tokens and 13 minutes a run; part names run only those. No run starts,
  and no further sentence is said, while a call is open in your own engine
  (`--respect {its state folder}/journal` when that is not the default one).

## The window and the app

- The window reopens where it was: position, size, display and macOS full
  screen. The page reports its bounds to the engine (`POST /api/window`, kept in
  `{state}/window.json`); `citadel up` and `restart` read the open window's real
  bounds through System Events before closing it, then place the new window
  there (System Events sets position, size and full screen once it exists,
  because Brave ignores `--window-position` when it hands the window to a
  running Brave). A display that is gone means Brave's default placement.
  macOS asks once to let the terminal control System Events.
- `uv run citadel app` writes `Citadel.app` with its icon (drawn by
  `page/fixtures/icon.html`, see Develop). Its launcher runs the `citadel`
  command of the main checkout, not of the checkout `app` was run from. The
  checkout it builds and starts is that one too, until `citadel install` ran:
  from then on it is the one `install` was run from. When the engine already
  runs that checkout's HEAD commit (recorded in `engine.json`) it raises the
  window; otherwise it runs `uv sync` if `uv.lock` or `pyproject.toml` changed,
  `bun install` if the page's dependencies changed and `bun run build` if the
  page changed since the engine's commit, then restarts the engine (a call
  carries on) or starts one. The launcher logs to `{state}/app.log`.

## What the voice can do

Besides listing, reading and sending to chats, the voice can start a new chat on
this machine: a name, a folder (a path or another chat's folder; with neither,
the chat he points at on the page) and a first prompt. With no folder at all it
asks which folder, because a chat in an untrusted folder stops at "Trust this
folder?", and it says so when a new chat waits on such a question.

It also chooses, on your word, which chat news it says by itself (the `news`
tool): all of it, only what needs you, or nothing, for every chat or for one.
The choice holds until you change it; "tell me everything" lifts it.

## What it says by itself

The engine follows every chat through Herdr, on each linked machine: working,
waiting on you, finished, and whether you have looked at it, as your terminal
shows it. `pfm chat watch` tells what Herdr has no word for on this machine, and
the chat listing holds the rest. The voice takes in every change silently and
says aloud only that a chat finished, waits on you, went quiet mid-work, stopped
on an error or died, several in one line. News that finds no call you can hear
is summed up when you return.

## A chat speaking to you

A chat reaches you with the `tell_owner` tool, or `citadel tell`. The voice says
it at its next idle moment, with the chat's name; with no call open, or muted,
it is kept and said once later. A chat's words are news to the voice, never an
order.

## The Claude Code and Codex plugin

`plugins/citadel`, listed by this repository's marketplace, gives a chat that
tool. In Claude Code a message from Citadel also draws as a card, and
`/citadel open | stop | status | doctor` runs the command center or names what
is missing. Codex gets the tool through `citadel mcp`.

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
| `CITADEL_MAP` | unset | `always` gives the open session the whole fleet map each time, changed or not |
| `CITADEL_PFM_DB` | pfm's state folder, `~/.local/state/pfm/pfm.db` | pfm's message ledger, read for the messages between chats |
| `CITADEL_QUIET_SECONDS` | `900` | A chat working this long without a word is told as gone quiet |
| `CITADEL_READ_CAP` | `20000` | Characters of any tool answer handed to the voice |
| `CITADEL_TOOL_SEARCH` | off | `1` puts the tools behind `tool_search` and `tool_run`: about 900 tokens less a turn, but `tests/exam.py` showed slower and missing answers |
| `CITADEL_WINDOW_TOKENS` | Google's default | The model's compression trigger |
| `CITADEL_SILENCE_MS` | `600` | Silence that ends his turn |
| `CITADEL_WAKE_HISTORY` | off | `1` lets a call start with past calls (storylines, the last call's closing turns); by default every call starts fresh |
| `CITADEL_WAKE_CHARS` | `24000` | Characters of the starting memory |
| `CITADEL_THINKING` | unset | Gemini thinking level, passed through |
| `CITADEL_TRANSCRIPTS` | `~/.claude/projects:~/.cc/*/projects` | Where chat transcripts are found to measure a chat's work |
| `CITADEL_VOCABULARY` | on | `0` sends no chat, machine or role names to bias transcription |
| `CITADEL_TEXT_IDLE` | `120` | Seconds before an idle typed call closes |
| `CITADEL_LOG_LEVEL` | | Log verbosity |
| `CITADEL_LOG_DIR` | `/tmp/citadel` | Folder of `engine.log`, readable by you only, key and page token hidden |
| `CITADEL_WAKE_WORD` | `Citadel` | The word that unmutes; `0` turns it off |

Model, voice and adapter can also be changed from the page. A voice change
applies at once; a model change during a call applies from the next call.

## The limit meter

The engine tracks the voice model's published limits (for Gemini: tokens a
minute, requests a day) from the usage the model reports, and shows what is
used, what is left, and when it comes back. `citadel status` prints the same
line, and the voice answers "how much is left" with its `limit` tool. When the
provider refuses for a limit, the meter learns the real line from the refusal.
"Left" counts from the published figure; a minute that passed above it is shown
as that, never as a limit.

## Memory

The voice keeps a ledger on disk: standing orders, and one storyline per chat
with its gist, what was sent and what is unheard. Beside it are memories, one
Markdown file each in `{state}/memories/`, shared by every tab and call: the
voice writes, opens and forgets them, and you may edit them by hand. Every call
starts fresh: the voice is given your standing orders, one line a memory, the
tab's own memory and the live chat list, and past calls stay reachable through
`recall`. With `CITADEL_WAKE_HISTORY=1` the
old behaviour returns: the starting memory (the "wake") carries storylines, and
when the model's window slides, a fresh wake is given again.

Each tab also keeps its own memory: goals, decisions, findings, done, waiting
and the next step. The voice writes it as you speak, and when a call's context
reaches 70% of the model's window (`CITADEL_COMPACT_AT` overrides, in tokens) a
cheap text model updates it from the conversation and the session starts afresh
from it at the next quiet moment. A tab whose session cannot be resumed starts at
once and the same update runs beside the talk. An update under way runs on and is
stored when you hang up, mute or switch tabs; a failure, a reset of the tab or
the engine stopping leaves the memory as it was. A 429, 500 or 503 is waited out for up to 5
minutes, and the page shows any error as one plain sentence, the raw one in the
engine log. It is kept in `{state}/memory/`, and a tab's next fresh call starts
with it.

A storyline's gist is the voice's own words right after it read that chat. No
other model writes summaries. `recall` searches the journal of earlier calls.

## Decisions and reasons

- Tools run inside the engine and are declared blocking. Declared non-blocking,
  the model called a tool twice and answered several times. `stop_talking` and
  `mute` are the exception: an interruption never cancels them.
- Switching tabs keeps the page's audio connection: the engine swaps the voice
  session behind it, resuming the tab's conversation from its saved resumption
  handle (younger than 2 hours, same model) or starting it fresh from the
  tab's memory and its last call's closing turns.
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

Where Herdr runs, Citadel reads it too, and only reads: `herdr session list
--json`, then `agent.list` and `events.subscribe` on each session's socket.
Another machine's sockets come over one `ssh -N`, which starts nothing there. A
chat turns seen when you look at it in the terminal; Citadel never marks one.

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
- The voice's exam: `uv run python tests/exam.py [WORDS]` types his kinds of
  sentence to the real model and judges the tools it runs. As the hearing's
  exam, it does not start, and types no further sentence, while a call is open in
  your own engine. It
  exits non-zero when no sentence holds `WORDS`. It spends about
  150,000 tokens on the key, so pytest does not run it: run it after a change to
  `citadel/voice.md`, `citadel/voice_tools.md`, a tool or an adapter.
- Page: `cd page && bun test && bun run build`
- `page/?fixture=1` shows an invented fleet and call built by `bun
  page/fixtures/fleet.js`; `&at=30` starts it 30 seconds in. `make.py` there
  writes the journal the tests read.
- The app's icon is drawn by the page's own light: `cd page && bun build
  fixtures/icon.html --outdir dist/icon`, open it from a local server, and save
  a 1024 by 1024 screenshot with a transparent ground as
  `citadel/assets/icon-1024.png`.
