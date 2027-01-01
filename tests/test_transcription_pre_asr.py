"""Pre-ASR router contract tests: stub CrispASR binary, no network, no GPU.

The stub mimics the real binary's two contracts — the ``--vad``-only run
(segment lines on stderr, no JSON, no transcription) and the ``-ojf``
decode — with payloads scripted per invocation, so the silence map, the
routing windows, the coverage rescue and the language annotation are
certified without the runtime. The mixed-language scenarios replay the
hot-words study's measured engine behaviour: inside one committed
window the engine returns only the matrix language and the foreign
insert's speech comes back wordless, which is what the rescue exists for.
"""

import json
import shutil
import threading
import wave
from pathlib import Path

import pytest

from application.services.transcription_cohere import CohereProvider
from application.services.transcription_models import TranscriptionSegment
from application.services.transcription_pre_asr import (
    SpeechSegment,
    build_routing_windows,
    parse_vad_segments,
    uncovered_speech,
)
from application.services.transcription_providers import (
    TranscriptionConfig,
    TranscriptionUnknownError,
)

FFMPEG = shutil.which("ffmpeg")
requires_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not available")

EMPTY_PAYLOAD = {
    "crispasr": {"backend": "cohere_v2", "model": "stub", "language": "en"},
    "transcription": [],
}

STUB_SOURCE = """
import json
import os
import sys


def _vad_stage(args):
    import wave as _wave

    if os.environ.get("STUB_VAD_FAIL"):
        print("stub vad failure", file=sys.stderr)
        return 3
    spec = os.environ.get("STUB_VAD_SEGMENTS")
    if spec is None:
        media = args[args.index("-f") + 1]
        with _wave.open(media) as handle:
            duration = handle.getnframes() / handle.getframerate()
        spans = [(0.1, max(0.2, duration - 0.1))]
    elif spec == "none":
        spans = []
    else:
        spans = [
            tuple(float(part) for part in item.split("-"))
            for item in spec.split(",")
        ]
    for index, (start, end) in enumerate(spans):
        print(
            "whisper_vad_segments_from_probs: VAD segment %d: "
            "start = %.2f, end = %.2f (duration: %.2f)"
            % (index, start, end, end - start),
            file=sys.stderr,
        )
    declared = len(spans)
    if os.environ.get("STUB_VAD_MISMATCH"):
        declared += 1
    print(
        "whisper_vad_segments_from_probs: "
        "Final speech segments after filtering: %d" % declared,
        file=sys.stderr,
    )
    return 0


def main():
    args = sys.argv[1:]
    if "--vad" in args:
        return _vad_stage(args)
    out_prefix = args[args.index("-of") + 1]
    counter_path = os.environ["STUB_COUNTER"]
    try:
        count = int(open(counter_path).read().strip())
    except Exception:
        count = 0
    with open(counter_path, "w") as handle:
        handle.write(str(count + 1))
    print(
        "cohere_v2: encoder 24 x d=768, decoder 4 x d=1024 (8/4 heads), "
        "vocab 16384, 14 languages, backend CPU",
        file=sys.stderr,
    )
    with open(os.environ["STUB_PAYLOADS"]) as handle:
        payloads = json.load(handle)
    payload = payloads[min(count, len(payloads) - 1)]
    with open(out_prefix + ".json", "w") as handle:
        json.dump(payload, handle)
    return 0


sys.exit(main())
"""


def _payload(language, words):
    """One -ojf payload; words are (text, from_ms, to_ms) chunk-local."""
    return {
        "crispasr": {"backend": "cohere_v2", "model": "stub", "language": language},
        "transcription": [
            {
                "text": " ".join(word[0] for word in words),
                "offsets": {
                    "from": words[0][1] if words else 0,
                    "to": words[-1][2] if words else 0,
                },
                "words": [
                    {"text": text, "offsets": {"from": start, "to": end}}
                    for text, start, end in words
                ],
            }
        ],
    }


def _write_wav(path: Path, seconds: float) -> str:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * int(16000 * seconds))
    return str(path)


@pytest.fixture()
def stub_env(tmp_path, monkeypatch):
    stub = tmp_path / "crispasr-stub"
    stub.write_text("#!/usr/bin/env python3\n" + STUB_SOURCE, encoding="utf-8")
    stub.chmod(0o755)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"stub model")
    counter = tmp_path / "counter.txt"
    payloads = tmp_path / "payloads.json"
    monkeypatch.setenv("SRT4U_COHERE_BIN", str(stub))
    monkeypatch.setenv("SRT4U_COHERE_MODEL", str(model))
    monkeypatch.setenv("STUB_COUNTER", str(counter))
    monkeypatch.setenv("STUB_PAYLOADS", str(payloads))
    monkeypatch.setenv("SRT4U_COHERE_DIR", str(tmp_path / "cohere-home"))

    def set_payloads(*items):
        payloads.write_text(json.dumps(list(items)), encoding="utf-8")

    set_payloads(EMPTY_PAYLOAD)
    return set_payloads


def _config(**overrides):
    values = {"model": "cohere-transcribe-2-nano", "language": "auto", "device": "cpu"}
    values.update(overrides)
    return TranscriptionConfig(**values)


def _run(stub_env, tmp_path, monkeypatch, *, vad, payloads, seconds=34, **cfg):
    monkeypatch.setenv("STUB_VAD_SEGMENTS", vad)
    stub_env(EMPTY_PAYLOAD, *payloads)
    media = _write_wav(tmp_path / "clip.wav", seconds)
    events = []
    result = CohereProvider().transcribe(
        media,
        _config(**cfg),
        progress_callback=lambda step, payload: events.append((step, payload)),
    )
    return result, events


# Silence map parsing


def test_vad_log_parsing_matches_the_real_log_shape():
    log = (
        "whisper_vad_segments_from_probs: Merged 5 adjacent segments, "
        "now have 46 segments\n"
        "whisper_vad_segments_from_probs: Final speech segments after "
        "filtering: 2\n"
        "whisper_vad_segments_from_probs: VAD segment 0: start = 0.26, "
        "end = 0.64 (duration: 0.38)\n"
        "whisper_vad_segments_from_probs: VAD segment 1: start = 5.70, "
        "end = 6.46 (duration: 0.76)\n"
    )
    assert parse_vad_segments(log) == [
        SpeechSegment(260, 640),
        SpeechSegment(5700, 6460),
    ]


def test_vad_log_parsing_rejects_unverifiable_output():
    with pytest.raises(ValueError):
        parse_vad_segments("no vad output at all")
    with pytest.raises(ValueError):
        parse_vad_segments(
            "whisper_vad_segments_from_probs: Final speech segments "
            "after filtering: 2\n"
            "whisper_vad_segments_from_probs: VAD segment 0: "
            "start = 0.26, end = 0.64 (duration: 0.38)\n"
        )
    assert (
        parse_vad_segments(
            "whisper_vad_segments_from_probs: Final speech segments "
            "after filtering: 0\n"
        )
        == []
    )


def test_vad_log_parsing_drops_degenerate_lines_after_the_count_agrees():
    # A zero-length line the binary counted must not fail the run: it
    # counts toward the agreement and is dropped only afterwards.
    log = (
        "whisper_vad_segments_from_probs: Final speech segments after "
        "filtering: 3\n"
        "whisper_vad_segments_from_probs: VAD segment 0: start = 0.26, "
        "end = 0.64 (duration: 0.38)\n"
        "whisper_vad_segments_from_probs: VAD segment 1: start = 2.00, "
        "end = 2.00 (duration: 0.00)\n"
        "whisper_vad_segments_from_probs: VAD segment 2: start = 5.70, "
        "end = 6.46 (duration: 0.76)\n"
    )
    assert parse_vad_segments(log) == [
        SpeechSegment(260, 640),
        SpeechSegment(5700, 6460),
    ]


# Routing windows


def test_windows_group_by_span_and_cut_only_in_silence():
    speech = [
        SpeechSegment(500, 12_000),
        SpeechSegment(13_000, 20_000),
        SpeechSegment(21_000, 33_000),
        SpeechSegment(40_000, 60_000),
    ]
    windows = build_routing_windows(speech, 60_000)
    # The first three fit one 35 s span; the fourth starts a new window.
    assert [(w.start_ms, w.end_ms) for w in windows] == [
        (500, 33_000),
        (40_000, 60_000),
    ]


def test_windows_keep_a_lone_long_segment_whole():
    windows = build_routing_windows([SpeechSegment(0, 50_000)], 50_000)
    assert [(w.start_ms, w.end_ms) for w in windows] == [(0, 50_000)]
    assert build_routing_windows([], 10_000) == []


def test_windows_never_exceed_the_cap_when_a_silence_exists():
    speech = [SpeechSegment(i * 10_000, i * 10_000 + 9_000) for i in range(12)]
    windows = build_routing_windows(speech, 120_000)
    assert all(w.end_ms - w.start_ms <= 35_000 for w in windows)
    assert windows[0].start_ms == 0
    assert windows[-1].end_ms == 119_000


# Coverage rescue detection


def test_uncovered_speech_finds_the_dropped_insert():
    speech = [
        SpeechSegment(500, 12_000),
        SpeechSegment(13_000, 20_000),
        SpeechSegment(21_000, 33_000),
    ]
    words = [(600, 11_500), (21_100, 32_500)]
    assert uncovered_speech(speech, words) == [SpeechSegment(13_000, 20_000)]


def test_uncovered_speech_ignores_short_gaps_and_partial_overlaps():
    speech = [SpeechSegment(0, 500), SpeechSegment(2_000, 5_000)]
    assert uncovered_speech(speech, []) == [SpeechSegment(2_000, 5_000)]
    # A word merely touching the segment's edge still counts as coverage.
    assert uncovered_speech(speech, [(4_900, 6_000)]) == []


# The study's mixed battery, replayed at router level


@requires_ffmpeg
def test_mixed_insert_in_the_middle_is_rescued(stub_env, tmp_path, monkeypatch):
    # ES matrix + EN insert, one window: the window decode (scripted to
    # the study's measurement) returns only the ES words.
    window = _payload(
        "es",
        [
            ("Hola", 100, 600),
            ("mundo.", 700, 1600),
            ("Seguimos", 20_500, 21_100),
            ("aquí.", 21_300, 22_000),
        ],
    )
    rescue = _payload("en", [("Welcome", 100, 700), ("friends.", 800, 1600)])
    result, _events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad="0.50-12.00,13.00-20.00,21.00-33.00",
        payloads=[window, rescue],
    )
    by_text = {segment.text: segment for segment in result.segments}
    assert by_text["Welcome friends."].language == "en"
    assert by_text["Hola mundo."].language == "es"
    assert by_text["Seguimos aquí."].language == "es"
    assert result.metadata["rescued_spans"] == 1
    assert result.metadata["language_switches"] == 2
    assert [span["language"] for span in result.metadata["language_spans"]] == [
        "es",
        "en",
        "es",
    ]
    assert result.metadata["language_oscillation_warning"] is False


@requires_ffmpeg
def test_mixed_insert_at_the_start_is_rescued(stub_env, tmp_path, monkeypatch):
    # The engine skips the foreign head and transcribes the matrix; the
    # head's speech is wordless and comes back through the rescue first.
    window = _payload(
        "es",
        [
            ("Esto", 7_600, 8_100),
            ("sigue.", 8_200, 9_000),
            ("Y", 20_000, 20_300),
            ("más.", 20_500, 21_100),
        ],
    )
    rescue = _payload("en", [("Cold", 100, 500), ("open.", 600, 1300)])
    result, _events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad="0.50-7.00,8.00-30.00",
        payloads=[window, rescue],
        seconds=31,
    )
    assert result.segments[0].text == "Cold open."
    assert result.segments[0].language == "en"
    assert all(segment.language == "es" for segment in result.segments[1:])
    assert result.metadata["language_switches"] == 1


@requires_ffmpeg
def test_mixed_insert_at_the_end_is_rescued(stub_env, tmp_path, monkeypatch):
    window = _payload("es", [("Cerramos", 100, 700), ("ya.", 800, 1400)])
    rescue = _payload("en", [("Stay", 100, 500), ("tuned.", 600, 1400)])
    result, _events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad="0.50-25.00,26.00-33.00",
        payloads=[window, rescue],
    )
    assert result.segments[-1].text == "Stay tuned."
    assert result.segments[-1].language == "en"
    assert result.metadata["rescued_spans"] == 1


@requires_ffmpeg
def test_mixed_spanish_insert_in_english_matrix(stub_env, tmp_path, monkeypatch):
    window = _payload(
        "en",
        [
            ("Welcome", 100, 700),
            ("back.", 800, 1500),
            ("We", 20_500, 20_800),
            ("continue.", 21_000, 21_900),
        ],
    )
    rescue = _payload("es", [("Un", 100, 300), ("paréntesis.", 400, 1400)])
    result, _events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad="0.50-12.00,13.00-20.00,21.00-33.00",
        payloads=[window, rescue],
    )
    by_text = {segment.text: segment for segment in result.segments}
    assert by_text["Un paréntesis."].language == "es"
    assert by_text["Welcome back."].language == "en"
    assert result.metadata["language_switches"] == 2


@requires_ffmpeg
def test_mixed_insert_as_its_own_window_needs_no_rescue(
    stub_env, tmp_path, monkeypatch
):
    # Spans past the 35 s cap: the insert forms its own window and is
    # decoded in its own language on the first pass already.
    first = _payload("es", [("Primera", 100, 700), ("parte.", 800, 1600)])
    insert = _payload("en", [("The", 100, 300), ("insert.", 400, 1200)])
    result, _events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad="0.50-30.00,31.00-38.00",
        payloads=[first, insert],
        seconds=39,
    )
    by_text = {segment.text: segment for segment in result.segments}
    assert by_text["The insert."].language == "en"
    assert by_text["Primera parte."].language == "es"
    assert result.metadata["routed_windows"] == 2
    assert result.metadata["rescued_spans"] == 0
    assert result.metadata["language_switches"] == 1


@requires_ffmpeg
def test_accented_pole_survives_deformed_not_lost(stub_env, tmp_path, monkeypatch):
    # One accented voice: the engine returns words for everything,
    # hispanized — nothing is wordless, so nothing is rescued.
    window = _payload(
        "es",
        [
            ("Hola", 100, 500),
            ("Terro", 12_500, 13_000),
            ("Afro,", 13_200, 13_900),
            ("seguimos.", 20_500, 21_400),
        ],
    )
    result, _events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad="0.50-12.00,13.00-20.00,21.00-33.00",
        payloads=[window],
    )
    texts = [segment.text for segment in result.segments]
    assert any("Terro" in text for text in texts)
    assert all(segment.language == "es" for segment in result.segments)
    assert result.metadata["rescued_spans"] == 0
    assert result.metadata["language_switches"] == 0


# Monolingual material: no false splits


@requires_ffmpeg
@pytest.mark.parametrize("language", ["es", "en"])
def test_monolingual_dense_speech_never_splits(
    stub_env, tmp_path, monkeypatch, language
):
    # Twelve speech segments over 120 s (the reference corpus's shape):
    # every window detects the one language and every segment is covered.
    vad = ",".join(f"{i * 10 + 0.5:.2f}-{i * 10 + 9.5:.2f}" for i in range(12))
    # Each routing window spans three speech segments; its payload puts
    # words inside every one of them, as a real decode of speech would.
    words = [
        word
        for base in (0, 10_000, 20_000)
        for word in (
            ("palabra", base + 100, base + 900),
            ("sigue.", base + 1000, base + 1900),
        )
    ]
    payloads = [_payload(language, words)] * 4
    result, _events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad=vad,
        payloads=payloads,
        seconds=121,
    )
    assert result.metadata["language_switches"] == 0
    assert result.metadata["languages"] == [language]
    assert result.metadata["rescued_spans"] == 0
    assert result.segments
    assert all(segment.language == language for segment in result.segments)
    assert result.language == language


# Oscillation warning (M-5) and the fixed-language path


@requires_ffmpeg
def test_oscillation_warns_and_is_recorded(stub_env, tmp_path, monkeypatch):
    # Five alternating windows: four switches cross the threshold.
    payloads = [
        _payload(lang, [("word", 100, 600), ("here.", 700, 1300)])
        for lang in ("es", "en", "es", "en", "es")
    ]
    vad = ",".join(f"{i * 36 + 0.5:.2f}-{i * 36 + 30.0:.2f}" for i in range(5))
    result, events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad=vad,
        payloads=payloads,
        seconds=181,
    )
    assert result.metadata["language_switches"] == 4
    assert result.metadata["language_oscillation_warning"] is True
    fired = [p for step, p in events if step == "language_oscillation"]
    assert len(fired) == 1
    assert fired[0]["language_switches"] == 4


@requires_ffmpeg
def test_fixed_language_disables_routing_detection(stub_env, tmp_path, monkeypatch):
    # With a user-fixed language there is no LID and no rescue: the
    # wordless insert stays the engine's business under that language.
    window = _payload("es", [("Solo", 100, 500), ("esto.", 600, 1300)])
    result, events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad="0.50-12.00,13.00-20.00",
        payloads=[window],
        seconds=21,
        language="es",
    )
    assert result.metadata["rescued_spans"] == 0
    assert result.metadata["language_switches"] == 0
    assert all(segment.language == "es" for segment in result.segments)
    assert not [step for step, _ in events if step == "language_oscillation"]


# The warning on the surfaces (CLI line, API job fields)


@requires_ffmpeg
def test_cli_transcribe_prints_the_language_warning(
    stub_env, tmp_path, monkeypatch, capsys
):
    from application import cli

    payloads = [
        _payload(lang, [("word", 100, 600), ("here.", 700, 1300)])
        for lang in ("es", "en", "es", "en", "es")
    ]
    vad = ",".join(f"{i * 36 + 0.5:.2f}-{i * 36 + 30.0:.2f}" for i in range(5))
    monkeypatch.setenv("STUB_VAD_SEGMENTS", vad)
    stub_env(EMPTY_PAYLOAD, *payloads)
    media = _write_wav(tmp_path / "clip.wav", 181)
    out = str(tmp_path / "out.srt")
    code = cli.main(
        ["transcribe", media, "--provider", "cohere", "-o", out, "--no-history"]
    )
    assert code == 0
    err = capsys.readouterr().err
    assert "language warning: the audio switches language 4 times" in err
    assert "short inserts in another language may be missed" in err


@requires_ffmpeg
def test_api_job_exposes_switches_and_the_warning_flag(stub_env, tmp_path, monkeypatch):
    from _waits import _wait_job
    from fastapi.testclient import TestClient

    from application.api.app import create_app

    window = _payload(
        "es",
        [
            ("Hola", 100, 600),
            ("mundo.", 700, 1600),
            ("Seguimos", 20_500, 21_100),
            ("aquí.", 21_300, 22_000),
        ],
    )
    rescue = _payload("en", [("Welcome", 100, 700), ("friends.", 800, 1600)])
    monkeypatch.setenv("STUB_VAD_SEGMENTS", "0.50-12.00,13.00-20.00,21.00-33.00")
    stub_env(EMPTY_PAYLOAD, window, rescue)
    media = _write_wav(tmp_path / "clip.wav", 34)
    with TestClient(create_app()) as client:
        with open(media, "rb") as handle:
            response = client.post(
                "/api/v1/transcribe",
                files={"file": ("clip.wav", handle, "audio/wav")},
                data={"provider": "cohere", "model": "cohere-transcribe-2-nano"},
            )
        assert response.status_code == 202
        job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "completed", job
    result = job["result"]
    assert result["language_switches"] == 2
    assert result["language_oscillation_warning"] is False


# VAD stage failure modes and the silent file


@requires_ffmpeg
def test_vad_count_mismatch_fails_typed(stub_env, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_VAD_MISMATCH", "1")
    stub_env(EMPTY_PAYLOAD)
    media = _write_wav(tmp_path / "clip.wav", 3)
    with pytest.raises(TranscriptionUnknownError):
        CohereProvider().transcribe(media, _config())


@requires_ffmpeg
def test_vad_nonzero_exit_fails_typed(stub_env, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_VAD_FAIL", "1")
    stub_env(EMPTY_PAYLOAD)
    media = _write_wav(tmp_path / "clip.wav", 3)
    with pytest.raises(TranscriptionUnknownError):
        CohereProvider().transcribe(media, _config())


@requires_ffmpeg
def test_pure_silence_transcribes_to_nothing(stub_env, tmp_path, monkeypatch):
    result, _events = _run(
        stub_env, tmp_path, monkeypatch, vad="none", payloads=[], seconds=5
    )
    assert result.success
    assert result.segments == []
    assert result.metadata["vad_speech_segments"] == 0
    assert result.metadata["routed_windows"] == 0
    assert result.metadata["language_switches"] == 0


# Segment annotation contract


def test_segment_language_defaults_to_none_and_serializes():
    segment = TranscriptionSegment(index=1, start_ms=0, end_ms=100, text="hi")
    assert segment.language is None
    assert segment.to_dict()["language"] is None
    segment.language = "es"
    assert segment.to_dict()["language"] == "es"


@requires_ffmpeg
def test_payload_without_language_annotates_none(stub_env, tmp_path, monkeypatch):
    # A decode with no detected language annotates None instead of
    # inventing one; the result language keeps its historical fallback.
    window = _payload("en", [("No", 100, 400), ("detection.", 500, 1200)])
    del window["crispasr"]["language"]
    result, _events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad="0.50-12.00",
        payloads=[window],
        seconds=13,
    )
    assert result.segments
    assert all(segment.language is None for segment in result.segments)
    assert result.language == "en"
    assert result.metadata["languages"] == []
    assert result.metadata["language_spans"][0]["language"] is None


@requires_ffmpeg
def test_rescue_without_detection_inherits_the_window_language(
    stub_env, tmp_path, monkeypatch
):
    # The rescue payload detects nothing: its words keep the language
    # of the window that contained the dropped insert.
    window = _payload(
        "es",
        [
            ("Hola", 100, 600),
            ("mundo.", 700, 1600),
            ("Seguimos", 20_500, 21_100),
            ("aquí.", 21_300, 22_000),
        ],
    )
    rescue = _payload("en", [("Welcome", 100, 700), ("friends.", 800, 1600)])
    del rescue["crispasr"]["language"]
    result, _events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad="0.50-12.00,13.00-20.00,21.00-33.00",
        payloads=[window, rescue],
    )
    by_text = {segment.text: segment for segment in result.segments}
    assert by_text["Welcome friends."].language == "es"
    assert result.metadata["rescued_spans"] == 1
    assert result.metadata["language_switches"] == 0


@requires_ffmpeg
def test_result_language_is_the_dominant_one(stub_env, tmp_path, monkeypatch):
    english = _payload(
        "en", [("Most", 100, 400), ("of", 500, 700), ("this.", 800, 1400)]
    )
    spanish = _payload("es", [("Poco.", 100, 600)])
    result, _events = _run(
        stub_env,
        tmp_path,
        monkeypatch,
        vad="0.50-30.00,31.00-38.00",
        payloads=[english, spanish],
        seconds=39,
    )
    assert result.language == "en"
    assert result.metrics is not None
    assert result.metrics.source_language == "en"


@requires_ffmpeg
def test_transcribe_events_reach_a_thread_local_cancel(stub_env, tmp_path):
    # Cancellation still lands while the routed flow is preparing.
    event = threading.Event()
    event.set()
    media = _write_wav(tmp_path / "clip.wav", 3)
    from application.services.transcription_providers import (
        TranscriptionCancelledError,
    )

    with pytest.raises(TranscriptionCancelledError):
        CohereProvider().transcribe(media, _config(), cancel_event=event)
