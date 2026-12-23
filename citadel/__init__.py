"""Citadel: one voice that hears its owner, speaks, and works a fleet of coding-agent chats.

- adapter/    the voice model behind one door: the contract, the registry, each provider's adapter
- quota.py    the provider's limits: usage and refusals in, meters and their sentences out
- events.py   the event contract: every kind of event and its fields
- journal.py  the append-only record of everything that happens; replay and recall read it
- key.py      the API key: loaded once, redacted everywhere
- faults.py   a failure as the page shows it: one plain sentence, the raw error in the log
- chats.py    the chat door: the only code that runs the chat layer
- herdr.py    Herdr's word on every agent of a machine: working, blocked, finished, looked at
- fleet.py    the fleet: Herdr, pfm's watcher and the listing become fleet events, a finished answer becomes chat.answered
- watcher.py  pfm's chat watcher and the reading of each machine's Herdr kept alive, what they say handed to the fleet
- news.py     what the voice is told of the fleet: silent changes, what is due aloud, the level he chose
- keyboard.py which chat he is typing in himself
- ledger.py   memory: standing orders, storylines, watches, and the wake a call starts from
- memory.py   the frontier: each lane's own memory of its conversation
- memories.py the memories: what the voice knows beyond one conversation, a file each, shared by every lane
- compaction.py a lane's frontier brought up to date by a text model, and the wake a session starts from
- remember.py the memories the voice missed, written by a text model beside each compaction
- tools.py    the tools the voice holds
- lanes.py    the tabs: separate conversations, the focused one, mute, each lane's handle and waiting news
- babble.py   transcript text a turn's audio cannot have said, cut from it
- voice.py    one call: the voice pipeline, and its frames turned into events
- hearing.py  whether he is heard: his microphone's level and state, and the turns his voice makes
- pace.py     the voice's sound on the line, whole and in time after a standstill
- ear.py      the wake word: what listens on this machine while Citadel is muted
- server.py   the local HTTP server: the page, the audio connection, the events socket
- told.py     what the voice says by itself: chats' messages kept on disk, and the one queue that hands it everything, one thing at a time
- signature.py  the signature under every message Citadel sends a chat, with the way back
- mcp.py      the tool tell_owner over MCP, beside each chat
- state.py    where the state lives and what an engine leaves there
- cli.py      the `citadel` command
- keeper.py   what brings the engine and the hot reload back whenever they end, and says why when it cannot
- launchd.py  the macOS agent that keeps the keeper itself running, from login on
- dev.py      hot reload: the newest code of a checkout, live after each quiet moment
- window.py   where the page's window sits, saved and restored
- app.py      the Spotlight app: its bundle, icon, launcher and build decision
"""

from importlib.metadata import version

__version__ = version("citadel")
