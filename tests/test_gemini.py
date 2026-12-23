import asyncio
import io
import struct
import wave
from types import SimpleNamespace

import pytest

from citadel.adapter import Refusal
from citadel.adapter.gemini import Gemini, wav_bytes


def test_wav_bytes_reads_back_as_the_pcm_it_was_given():
    samples = [0, 1000, -1000, 32767, -32768]
    data = wav_bytes(struct.pack("<5h", *samples), 24000)
    assert data[:4] == b"RIFF"
    with wave.open(io.BytesIO(data)) as file:
        assert (file.getframerate(), file.getnchannels(), file.getsampwidth(), file.getnframes()) == (24000, 1, 2, 5)
        assert struct.unpack("<5h", file.readframes(5)) == tuple(samples)


@pytest.mark.parametrize(
    ("text", "refusal"),
    [
        (
            "429 RESOURCE_EXHAUSTED. Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_input_token_count, limit: 65000. Please retry in 17.535s.",
            Refusal("tokens-minute", 17.535),
        ),
        (
            "429 RESOURCE_EXHAUSTED. Quota exceeded for metric: generativelanguage.googleapis.com/generate_requests_per_model_per_day, limit: 20 'retryDelay': '41s'",
            Refusal("sessions-day", 41.0),
        ),
        ("429 RESOURCE_EXHAUSTED. Quota exceeded for metric: generate_requests_per_model, limit: 5", Refusal("sessions-minute", None)),
        ("429 RESOURCE_EXHAUSTED", Refusal(None, None)),
        ("the socket closed after 4290 ms", None),
        ("1011 internal error", None),
    ],
)
def test_a_refusal_names_the_limit_google_named_and_its_wait(text, refusal):
    assert Gemini().refusal(text) == refusal


def _settings():
    from citadel.adapter import gemini

    service = Gemini().service(key="k", model="models/gemini-4-live", voice="Charon", instruction="", tools=None, trigger=None, vocabulary=["alpha"], on_state=lambda *a: None, on_expired=lambda: None)
    assert isinstance(service, gemini.Live)
    return service


def test_a_non_blocking_tool_adds_no_words_to_the_instruction():
    service = Gemini().service(key="k", model="models/gemini-4-live", voice="Charon", instruction="Be brief.", tools=None, trigger=None, vocabulary=[], on_state=lambda *a: None, on_expired=lambda: None)

    async def run(params):
        return None

    service.register_function("stop_talking", run, cancel_on_interruption=False)
    service._sync_extension_tools()
    service._compose_system_instruction()
    assert (service._settings.system_instruction, service._function_is_async("stop_talking")) == ("Be brief.", True)


def test_the_calls_own_detector_makes_his_turns_and_not_googles():
    service = _settings()
    assert (service._vad_disabled, service._user_audio_preroll_secs) == (True, 1.0)


@pytest.mark.parametrize(("terms", "sent"), [(["alpha", "gitter"], ["alpha", "gitter"]), ([], None)])
def test_the_vocabulary_biases_the_input_transcription_and_none_leaves_pipecats_default(monkeypatch, terms, sent):
    import asyncio

    from google.genai.types import AudioTranscriptionConfig, LiveConnectConfig
    from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService

    seen = []

    async def base(self, config):
        seen.append(config.input_audio_transcription)

    monkeypatch.setattr(GeminiLiveLLMService, "_connection_task_handler", base)
    service = _settings()
    service._vocabulary = terms
    config = LiveConnectConfig(input_audio_transcription=AudioTranscriptionConfig())
    asyncio.run(service._connection_task_handler(config))
    assert [t.custom_vocabulary for t in seen] == [sent]


@pytest.mark.parametrize(("speaking", "resting", "sent"), [(False, False, 2), (True, False, 0), (False, True, 0)])  # within his turn his own sound goes; a muted session gets nothing
def test_a_session_nobody_speaks_to_is_given_a_sign_of_life_every_half_minute_which_reaches_no_one_else(monkeypatch, speaking, resting, sent):
    import asyncio
    from types import SimpleNamespace

    from google.genai.types import LiveConnectConfig
    from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService

    from citadel.adapter import gemini

    slept, signs, frames, real = [], [], [], asyncio.sleep

    async def sleep(seconds):
        slept.append(seconds)
        await real(0)

    async def send(audio):
        signs.append((audio.data, audio.mime_type))

    async def push(self, frame, direction=None):
        frames.append(frame)

    async def base(self, config):
        for _ in range(100):
            if len(slept) < 3:
                await real(0)

    monkeypatch.setattr(gemini.asyncio, "sleep", sleep)
    monkeypatch.setattr(GeminiLiveLLMService, "_connection_task_handler", base)
    monkeypatch.setattr(GeminiLiveLLMService, "push_frame", push)  # the call's events, so his words, the news and the memory, come from frames alone
    service = _settings()
    service.resting = resting
    service._session, service._ready_for_realtime_input, service._user_is_speaking = SimpleNamespace(send_realtime_input=send), True, speaking
    asyncio.run(service._connection_task_handler(LiveConnectConfig()))
    assert (slept, signs, frames) == ([30.0] * 3, [(bytes(640), "audio/pcm;rate=16000")] * sent, [])


@pytest.mark.parametrize(
    ("error", "handle", "waits", "expired"),
    [
        ("1006 None. abnormal closure [internal]", "h-1", [], 0),
        ("1008 None. BidiGenerateContent session is already connected to an existing client", None, [3.0], 1),
        ("1008 None. BidiGenerateContent session not found or expired", None, [], 1),
        ("1008 None. BidiGenerateContent session not found", None, [], 1),  # what a handle it never issued gets
    ],
)
def test_a_handle_google_refuses_is_given_up_at_once_while_other_drops_resume_with_it(monkeypatch, error, handle, waits, expired):
    import asyncio

    from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService

    from citadel.adapter import gemini

    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    async def base(self, error):
        return True

    monkeypatch.setattr(gemini.asyncio, "sleep", sleep)
    monkeypatch.setattr(GeminiLiveLLMService, "_handle_connection_error", base)
    service = _settings()
    service._session_resumption_handle = "h-1"
    told = []
    service._on_expired = lambda: told.append(service._session_resumption_handle)
    again = asyncio.run(service._handle_connection_error(Exception(error)))
    assert (again, service._session_resumption_handle, slept, told) == (not expired, handle, waits, [None] * expired)


def test_a_turn_google_ends_early_is_logged_with_its_reason(monkeypatch):
    import asyncio

    from google.genai.types import LiveServerContent, LiveServerMessage, TurnCompleteReason
    from loguru import logger

    lines = []
    sink = logger.add(lambda line: lines.append(line.record["message"]))
    message = LiveServerMessage(server_content=LiveServerContent(turn_complete_reason=TurnCompleteReason.MALFORMED_FUNCTION_CALL))
    asyncio.run(_settings()._handle_server_message(message))
    logger.remove(sink)
    assert [line for line in lines if "ended early" in line] == [f"the turn ended early: {TurnCompleteReason.MALFORMED_FUNCTION_CALL}"]


class _Models:
    def __init__(self, text):
        self.text, self.asked = text, []

    async def generate_content(self, *, model, contents, config):
        self.asked.append((model, contents, config.system_instruction, config.response_json_schema, config.response_mime_type))
        return type("Answer", (), {"text": self.text})()


def _client(monkeypatch, text):
    models = _Models(text)
    monkeypatch.setattr("google.genai.Client", lambda api_key: type("Client", (), {"aio": type("Aio", (), {"models": models})()})())
    return models


@pytest.mark.parametrize(("model_env", "model"), [(None, "models/gemini-3.5-flash-lite"), ("models/other", "models/other")])
def test_text_asks_the_cheap_model_for_json_by_schema_and_parses_the_answer(monkeypatch, model_env, model):
    import asyncio

    monkeypatch.delenv("CITADEL_COMPACT_MODEL", raising=False)
    if model_env:
        monkeypatch.setenv("CITADEL_COMPACT_MODEL", model_env)
    models = _client(monkeypatch, '{"add": []}')
    schema = {"type": "object"}
    assert asyncio.run(Gemini().text("k", "be brief", "the transcript", schema)) == {"add": []}
    assert models.asked == [(model, "the transcript", "be brief", schema, "application/json")]


@pytest.mark.parametrize(("text", "message"), [("no json", "did not answer JSON: 'no json'"), ("[1]", "answered list, not an object"), (None, "did not answer JSON: ''")])
def test_text_that_is_not_a_json_object_is_an_error_naming_the_model(monkeypatch, text, message):
    import asyncio

    _client(monkeypatch, text)
    with pytest.raises(RuntimeError, match=message):
        asyncio.run(Gemini().text("k", "s", "u", {}))


@pytest.mark.parametrize(("context", "calls"), [(object(), [("calls", False)]), (None, [])])  # None: no context frame has reached the session yet
def test_another_voice_takes_a_fresh_session_seeded_from_the_context_never_the_resumption_handle(context, calls):
    import asyncio
    from types import SimpleNamespace

    from citadel.adapter.gemini import Gemini

    steps = []

    class Live:
        seeded = asyncio.Event()
        Settings = SimpleNamespace
        _sent_system_instruction = "be brief"
        _session_resumption_handle = "h-old"
        _context = context

        async def _update_settings(self, delta):
            steps.append(("settings", getattr(delta, "voice", None), getattr(delta, "system_instruction", None)))

        async def _reconnect(self):
            steps.append(("reconnect", self._session_resumption_handle))

        async def _process_completed_function_calls(self, send_new_results):
            assert self._context is not None  # as pipecat's does
            steps.append(("calls", send_new_results))

    asyncio.run(Gemini().reconfigure(Live(), None, "Zephyr"))
    assert steps == [("settings", "Zephyr", None), ("settings", None, "be brief"), ("reconnect", None), *calls]



@pytest.mark.parametrize(("seeded", "broken", "taken"), [(True, False, True), (True, True, False), (False, False, False)])
def test_context_goes_into_the_open_session_without_asking_for_an_answer(seeded, broken, taken):
    sent = []

    class Session:
        async def send_client_content(self, **content):
            sent.append(content)
            if broken:
                raise ConnectionError("the socket closed")

    service = SimpleNamespace(seeded=asyncio.Event(), _session=Session())
    if seeded:
        service.seeded.set()
    assert asyncio.run(Gemini().inform(service, "The fleet changed.")) is taken
    assert sent == [{"turns": {"role": "user", "parts": [{"text": "The fleet changed."}]}, "turn_complete": False}] * seeded


class _Code(Exception):
    def __init__(self, code, said=""):
        super().__init__(said or f"{code} from the provider")
        self.code = code


@pytest.mark.parametrize(
    ("errors", "waits", "answered"),
    [
        pytest.param([_Code(429, "429 RESOURCE_EXHAUSTED. Please retry in 57.7s.")], [57.7], True, id="named in words"),
        pytest.param([_Code(429, "429 {'retryDelay': '31s'}")], [31.0], True, id="RetryInfo"),
        pytest.param([_Code(503), _Code(500), _Code(429), _Code(503)], [20.0, 40.0, 60.0, 60.0], True, id="unnamed"),
        pytest.param([_Code(503)] * 9, [20.0, 40.0, 60.0, 60.0, 60.0, 60.0], False, id="gives up at five minutes"),
        pytest.param([_Code(429, "retry in 301s")], [], False, id="a wait too long"),
        pytest.param([_Code(400)], [], False, id="nothing a wait cures"),
    ],
)
def test_a_text_call_waits_out_what_passes(monkeypatch, errors, waits, answered):
    import asyncio

    slept, left = [], list(errors)

    class Models:
        async def generate_content(self, *, model, contents, config):
            if left:
                raise left.pop(0)
            assert config.thinking_config.thinking_level.value.lower() == "medium"
            return type("Answer", (), {"text": "{}"})()

    async def sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr("google.genai.Client", lambda api_key: type("C", (), {"aio": type("A", (), {"models": Models()})()})())
    monkeypatch.setattr(asyncio, "sleep", sleep)
    call = Gemini().text("k", "s", "u", {}, think="medium")
    if answered:
        assert asyncio.run(call) == {}
    else:
        with pytest.raises(_Code):
            asyncio.run(call)
    assert slept == waits


def test_only_the_end_of_an_uninterrupted_turn_of_google_is_judged_for_its_sound(tmp_path, monkeypatch):
    """Google's messages through the real service: what pipecat makes of them decides which replies are judged."""
    from google.genai.types import Blob, Content, LiveServerContent, LiveServerMessage, Part, Transcription, UsageMetadata
    from pipecat.frames.frames import InterruptionFrame
    from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService

    from citadel.journal import Journal
    from citadel.voice import DOWN, Tap

    service = _settings()
    service._sample_rate = 24000
    tap = Tap(Journal(tmp_path), "c-1", "audio", Gemini())
    unsaid = []
    tap.on_unsaid = lambda chars, seconds: unsaid.append((chars, round(seconds, 2)))

    async def push(self, frame, direction=DOWN):
        tap.frame("llm", frame, direction)

    monkeypatch.setattr(GeminiLiveLLMService, "push_frame", push)

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(service, "stop_ttfb_metrics", nothing)

    async def sends(text="", seconds=0.0, done=False):
        audio = Content(parts=[Part(inline_data=Blob(data=bytes(int(seconds * 24000) * 2), mime_type="audio/pcm;rate=24000"))]) if seconds else None
        content = LiveServerContent(model_turn=audio, output_transcription=Transcription(text=text) if text else None, turn_complete=done or None)
        await service._handle_server_message(LiveServerMessage(server_content=content, usage_metadata=UsageMetadata() if done else None))

    async def scene():
        await sends("There are seven days ", 0.03)
        await sends("in a week.")
        await sends(done=True)
        assert unsaid == [(31, 0.03)], "silent"
        await sends("There are seven days ", 2.0)
        await sends(done=True)
        await sends("in a week.")  # after the end of its turn
        await sends(done=True)
        await sends("There are seven days ", 0.5)
        await service._handle_interruption()
        await service.push_frame(InterruptionFrame())
        await sends("in a week.", 0.03)
        await sends(done=True)
        assert unsaid == [(31, 0.03)], "words after the end, or the rest of an answer he cut off"

    asyncio.run(scene())
