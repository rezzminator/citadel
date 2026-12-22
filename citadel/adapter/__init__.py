"""The voice model behind one door: everything Citadel knows of a provider lives in one adapter.

- Adapter: the base class an adapter subclasses; Model, Limit, Voice, Refusal: what it describes.
- names, load: the registered adapters (Python entry points, group `citadel.adapters`), one by name.
- DEFAULT: the adapter a setting names when it names none.
- NextCall: raised by an adapter that cannot change model or voice on an open session.

- gemini.py   Google's Gemini Live, Citadel's own adapter

A third party plugs one in by installing a package whose entry point in `citadel.adapters` names its
Adapter subclass, then setting CITADEL_ADAPTER (or the page's settings) to its name.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import Any

GROUP = "citadel.adapters"
DEFAULT = "gemini"


@dataclass(frozen=True)
class Limit:
    id: str  # "tokens-minute": unique inside a model
    label: str  # "tokens a minute": the words the page and the voice use
    counts: str  # "tokens" | "turns" | "sessions": what one unit is
    amount: int  # the published ceiling
    seconds: int  # the rolling window's length
    source: str  # where the number was read, with the date


@dataclass(frozen=True)
class Model:
    id: str  # as the provider names it
    label: str
    context: int  # the context window in tokens
    trigger: int  # tokens at which the provider starts dropping old turns
    limits: tuple[Limit, ...]


@dataclass(frozen=True)
class Voice:
    id: str
    word: str  # the provider's one-word description, "" when it gives none


@dataclass(frozen=True)
class Refusal:
    limit: str | None  # the Limit.id the provider named, None when it named none
    retry: float | None  # seconds the provider said to wait, None when it said none


class NextCall(Exception):
    """The adapter cannot change this on an open session: the setting applies from the next call."""


class Adapter:
    """A voice model provider. A new adapter overrides what differs; `service` is the one it must write."""

    name = ""  # "gemini": the settings value, the key file's stem
    label = ""  # "Gemini Live"
    provider = ""  # "Google": for sentences such as "Google's free limit"
    key_env = ""  # "GEMINI_API_KEY"
    models: tuple[Model, ...] = ()
    voices: tuple[Voice, ...] = ()
    model = ""  # default model id
    voice = ""  # default voice id

    def service(self, *, key: str, model: str, voice: str, instruction: str, tools: Any, trigger: int | None, vocabulary: list[str], on_state: Any, on_expired: Any, handle: str | None = None) -> Any:
        """A Pipecat LLM service ready for the pipeline, started with `tools` (a ToolsSchema) and
        `instruction`, its speech recognition biased toward `vocabulary` (names to hear right; may be empty), its context compressed from `trigger` tokens (None: the provider's default);
        with `handle`, its first session resumes the conversation that handle names (the opening context is then empty).
        It calls on_state("connecting"|"ready"|"reconnecting"|"lost", detail), on_expired() when the provider
        no longer takes the handle (the caller then resumes without one), and carries `seeded`, an
        asyncio.Event set once it takes input. A refusal is pushed as a permanent error at once, never retried."""
        raise NotImplementedError(f"the {self.name} adapter has no service")

    async def reconfigure(self, service: Any, model: str | None, voice: str | None) -> None:
        """Another model or voice on the open session."""
        raise NextCall(f"{self.label} changes model and voice from the next call")

    def handle(self, service: Any) -> str | None:
        """The resumption handle the open session can be resumed from later; None: it cannot."""
        return None

    async def rest(self, service: Any) -> None:
        """Closes the session and keeps the service: nothing reaches the provider until `resume`. Also before the
        pipeline starts, so that it starts without a session. Clears `seeded`."""
        raise NotImplementedError(f"the {self.name} adapter cannot rest")

    async def resume(self, service: Any, instruction: str, handle: str | None) -> None:
        """The one door that swaps the conversation behind an open pipeline (a lane switch, a compaction):
        the session reconnects with `instruction`; with `handle` it resumes that conversation, without one
        it is seeded from the pipeline's context, which the caller set first. Sets `seeded` again once it takes input."""
        raise NotImplementedError(f"the {self.name} adapter cannot swap its session")

    async def inform(self, service: Any, text: str) -> bool:
        """Puts `text` into the open session as context the model reads without answering, past the pipeline, whose
        frames an interruption drops, and its context, which a new session is seeded from. False: the session did not take it."""
        return False

    def refusal(self, text: str) -> Refusal | None:
        """A Refusal when this error text is the provider refusing for a limit, else None."""
        return None

    def spent(self, usage: Any) -> dict[str, Any]:
        """The `usage` event's fields from a Pipecat LLMTokenUsage."""
        return {
            "prompt": usage.prompt_tokens,
            "completion": usage.completion_tokens,
            "reasoning": usage.reasoning_tokens,
            "audio_in": usage.input_audio_tokens,
            "audio_out": usage.output_audio_tokens,
            "window": usage.prompt_tokens,
        }

    def tokens(self, usage_event: dict[str, Any]) -> int:
        """What one turn counts against a "tokens" limit."""
        return int(usage_event["prompt"]) + int(usage_event["completion"])

    async def check(self, key: str, model: str) -> None:
        """One session opens and closes; raises what the provider answered."""
        raise NotImplementedError(f"the {self.name} adapter has no check")

    async def sample(self, *, key: str, model: str, voice: str, text: str) -> bytes:
        """WAV bytes (RIFF, PCM16 mono) of `voice` speaking `text`."""
        raise NotImplementedError(f"the {self.name} adapter has no voice samples")

    async def text(self, key: str, system: str, user: str, schema: dict[str, Any], think: str | None = None) -> dict[str, Any]:
        """One structured text-model call on the provider's cheap text model: `system` and `user` in, the
        answer parsed as JSON shaped by `schema` (a JSON schema) out; `think`, the model's thinking level. A refusal or
        fault that passes is waited out here. Raises what the provider answered."""
        raise NotImplementedError(f"the {self.name} adapter has no text model")

    # -- lookups every caller shares ---------------------------------------------------------------

    def model_of(self, model_id: str) -> Model | None:
        return next((m for m in self.models if m.id == model_id), None)

    def settings(self) -> dict[str, Any]:
        """The adapter as the page's settings show it."""
        return {
            "adapter": self.name,
            "label": self.label,
            "provider": self.provider,
            "models": [{"id": m.id, "label": m.label, "context": m.context, "trigger": m.trigger} for m in self.models],
            "voices": [{"id": v.id, "word": v.word} for v in self.voices],
        }


def _points() -> dict[str, Any]:
    """The entry points by name; a name two packages register maps to None, which `load` refuses."""
    found: dict[str, Any] = {}
    for point in entry_points(group=GROUP):
        found[point.name] = None if point.name in found else point
    return found


def names() -> list[str]:
    """The registered adapters' names, sorted."""
    return sorted(_points())


_loaded: dict[str, Adapter] = {}


def load(name: str) -> Adapter:
    """The adapter registered as `name`, one instance per name; raises ValueError naming the registered ones."""
    if name in _loaded:
        return _loaded[name]
    points = _points()
    if name not in points:
        raise ValueError(f"no voice adapter named {name!r}; registered: {', '.join(sorted(points)) or 'none'}")
    if points[name] is None:
        raise ValueError(f"the voice adapter {name!r} is registered by more than one package")
    try:
        found = points[name].load()()
    except Exception as error:
        raise ValueError(f"the voice adapter {name!r} failed to load: {error}") from error
    if not isinstance(found, Adapter):
        raise ValueError(f"the voice adapter {name!r} is not a citadel.adapter.Adapter")
    _loaded[name] = found
    return found
