"""P6 surface parity: the same job through every surface, one result.

The ASR chain's founding invariant, certified end to end: the same input
under the same configuration produces the same subtitle bytes and the
same declared result (engine, backend, languages, hot-word fires, polish
state) through the GUI, the CLI, the API and the pipeline — and the
pipeline agrees with the loose transcribe/translate routes. Two floors:
byte-for-byte for the deterministic stages, declared equivalence for
the model stages (same facts, same names, same values on every surface
that exposes them). Per-run timing fields (processing durations,
real-time factor) are the only fields allowed to differ and are excluded
from every comparison. The battery drives the chain's own stubs — a
CrispASR stand-in binary, a fake Marian runtime, a stub polish server —
so it needs no downloads and no real binaries; what only the real
binaries can close stays with the laptop session, not here.

Declared surface differences, pinned here rather than forced: the
transcribe CLI's ``--stats-json`` prints the metrics object (its
documented contract) while the API and the pipeline expose the full
declared result; history rows (schema v3) carry aggregates only, so the
backend and the hot-word fires live in the declared result and the API
payload, not in history; ``PipelineConfig`` has no hot-word fields on
any surface, so the pipeline always runs the chain defaults; the API
enables the polish layer through saved settings, like the GUI, not per
request.
"""

import hashlib
import json
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from _waits import _wait_job

from application import cli
from application.services import engine_client
from application.services.config_service import ConfigService
from application.services.history_store import HistoryStore
from application.services.media_pipeline import (
    MediaPipeline,
    PipelineConfig,
    record_pipeline_result,
)
from application.services.subtitle_service import SubtitleService
from application.services.transcription_cohere import MODEL_ID
from application.services.transcription_service import TranscriptionService
from application.services.translation_service import TranslationService

_ROW_KEYS = (
    "operation",
    "provider",
    "requested_provider",
    "model",
    "source_language",
    "target_language",
    "number_of_cues",
    "media_duration_ms",
    "file_format",
    "success",
    "error_type",
)


def _only_row(db_path, operation):
    rows = HistoryStore(db_path).recent_runs(operation=operation, limit=5)
    assert len(rows) == 1
    return {key: rows[0][key] for key in _ROW_KEYS}


def _stats_json(stdout, marker):
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith("{") and marker in line:
            return json.loads(line)
    raise AssertionError(f"no stats JSON line carrying {marker!r}")


# The CrispASR stand-in: same contract as the P1 stub (VAD stage on
# stderr, payload per counter, backend declared on stderr).
_CRISPASR_STUB = """
import json
import os
import sys


def _vad_stage(args):
    import wave as _wave

    media = args[args.index("-f") + 1]
    with _wave.open(media) as handle:
        duration = handle.getnframes() / handle.getframerate()
    print(
        "whisper_vad_segments_from_probs: VAD segment 0: "
        "start = 0.10, end = %.2f (duration: %.2f)"
        % (duration - 0.1, duration - 0.2),
        file=sys.stderr,
    )
    print(
        "whisper_vad_segments_from_probs: "
        "Final speech segments after filtering: 1",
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
        "crispasr 0.8.61 (git 1c8cfaab, Release) [backends: cpu,cuda]",
        file=sys.stderr,
    )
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

# One mishearing the seed dictionary corrects (carpanito -> Carpanedo),
# so every surface must also agree on the recorded hot-word fire.
_WORDS = (
    ("Carpanito", 200, 600),
    ("holds", 650, 900),
    ("the", 950, 1100),
    ("door.", 1150, 1500),
    ("Then", 1800, 2050),
    ("silence", 2100, 2500),
    ("falls", 2550, 2850),
    ("again.", 2900, 3300),
)


def _stamp(ms):
    return f"00:00:{ms // 1000:02d},{ms % 1000:03d}"


def _payload():
    words = [
        {
            "timestamps": {"from": _stamp(start), "to": _stamp(end)},
            "offsets": {"from": start, "to": end},
            "text": f" {word}",
            "probability": 0.9,
        }
        for word, start, end in _WORDS
    ]
    return {
        "crispasr": {"backend": "cohere_v2", "model": "stub", "language": "en"},
        "transcription": [
            {
                "timestamps": {"from": "00:00:00,000", "to": "00:00:03,300"},
                "offsets": {"from": 0, "to": 3300},
                "text": " Carpanito holds the door. Then silence falls again.",
                "words": words,
            }
        ],
    }


@pytest.fixture()
def cohere_env(monkeypatch, tmp_path):
    """Point the Cohere provider at the stand-in binary; return the WAV."""
    stub = tmp_path / "crispasr"
    stub.write_text(f"#!/usr/bin/env python3\n{_CRISPASR_STUB}", encoding="utf-8")
    stub.chmod(0o755)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"stub-model")
    payloads = tmp_path / "payloads.json"
    payloads.write_text(json.dumps([_payload()]), encoding="utf-8")
    monkeypatch.setenv("SRT4U_COHERE_BIN", str(stub))
    monkeypatch.setenv("SRT4U_COHERE_MODEL", str(model))
    monkeypatch.setenv("SRT4U_COHERE_DIR", str(tmp_path / "cohere"))
    monkeypatch.setenv("STUB_COUNTER", str(tmp_path / "counter.txt"))
    monkeypatch.setenv("STUB_PAYLOADS", str(payloads))
    wav = tmp_path / "clip.wav"
    with wave.open(str(wav), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * (16000 * 7 // 2))
    return wav


def _direct_transcription(wav):
    service = TranscriptionService()
    result = service.transcribe_file(str(wav))
    assert result.success
    assert result.metadata["hotword_fire_count"] == 1
    return result


def _declared_transcription(result):
    payload = result.to_dict()
    payload.pop("processing_time_ms")
    payload.pop("duration_ms")
    metrics = payload["metrics"]
    metrics.pop("processing_duration_ms")
    metrics.pop("real_time_factor")
    return payload


def _declared_metrics(metrics):
    payload = dict(metrics)
    payload.pop("processing_duration_ms")
    payload.pop("real_time_factor")
    return payload


def _expected_transcription_row(result):
    return {
        "operation": "transcription",
        "provider": result.provider,
        "requested_provider": result.provider,
        "model": result.model,
        "source_language": result.language,
        "target_language": None,
        "number_of_cues": len(result.segments),
        "media_duration_ms": result.metrics.media_duration_ms,
        "file_format": "srt",
        "success": 1,
        "error_type": None,
    }


def test_transcription_direct_anchor_records_the_shared_row(cohere_env, tmp_path):
    result = _direct_transcription(cohere_env)
    db = tmp_path / "direct.db"
    HistoryStore(db).record_transcription_result(
        result, file_path=str(cohere_env), file_format="srt"
    )
    assert _only_row(db, "transcription") == _expected_transcription_row(result)
    rendered = TranscriptionService().render(result, "srt")
    assert "Carpanedo holds the door." in rendered
    assert "Then silence falls again." in rendered


def test_transcription_cli_matches_direct(cohere_env, tmp_path, capsys):
    direct = _direct_transcription(cohere_env)
    out = tmp_path / "cli.srt"
    db = tmp_path / "cli.db"
    code = cli.main(
        [
            "transcribe",
            str(cohere_env),
            "-o",
            str(out),
            "--stats-json",
            "--db",
            str(db),
        ]
    )
    assert code == 0
    assert out.read_text(encoding="utf-8") == TranscriptionService().render(
        direct, "srt"
    )
    stats = _stats_json(capsys.readouterr().out, "segment_count")
    assert _declared_metrics(stats) == _declared_metrics(direct.metrics.to_dict())
    assert _only_row(db, "transcription") == _expected_transcription_row(direct)


def test_transcription_api_matches_direct(cohere_env, client, monkeypatch, tmp_path):
    direct = _direct_transcription(cohere_env)
    db = tmp_path / "api.db"
    monkeypatch.setenv("SRT4U_HISTORY_DB", str(db))
    with open(cohere_env, "rb") as handle:
        response = client.post(
            "/api/v1/transcribe",
            files={"file": ("clip.wav", handle, "audio/wav")},
            data={"model": MODEL_ID, "language": "auto", "output_format": "srt"},
        )
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "completed", job
    payload = job["result"]
    assert payload["output_content"] == TranscriptionService().render(direct, "srt")
    assert _declared_metrics(payload["metrics"]) == _declared_metrics(
        direct.metrics.to_dict()
    )
    metadata = direct.metadata
    assert payload["backend_mismatch"] == metadata["backend_mismatch"]
    assert payload["backend_declarations"] == metadata["backend_declarations"]
    assert payload["language_switches"] == metadata["language_switches"]
    assert (
        payload["language_oscillation_warning"]
        == metadata["language_oscillation_warning"]
    )
    assert payload["hotword_fire_count"] == metadata["hotword_fire_count"] == 1
    assert payload["hotword_fires"] == metadata["hotword_fires"]
    assert _only_row(db, "transcription") == _expected_transcription_row(direct)


def test_transcription_gui_matches_direct(cohere_env, qtbot, monkeypatch, tmp_path):
    from application.ui.main_window import MainWindow, TranscribeWorker

    direct = _direct_transcription(cohere_env)
    db = tmp_path / "gui.db"
    monkeypatch.setenv("SRT4U_HISTORY_DB", str(db))
    win = MainWindow()
    qtbot.addWidget(win)
    worker = TranscribeWorker(
        win.transcription_service, str(cohere_env), MODEL_ID, "auto", ""
    )
    captured = []
    worker.completed.connect(captured.append)
    worker.run()
    assert len(captured) == 1
    result = captured[0]
    assert _declared_transcription(result) == _declared_transcription(direct)
    win.current_media_path = str(cohere_env)
    win._on_transcribe_completed(result)
    saved = Path(win.saved_output_path).read_text(encoding="utf-8")
    assert saved == TranscriptionService().render(direct, "srt")
    assert _only_row(db, "transcription") == _expected_transcription_row(direct)


def test_transcription_pipeline_matches_direct(cohere_env, tmp_path):
    direct = _direct_transcription(cohere_env)
    out = tmp_path / "pipeline.srt"
    config = PipelineConfig(
        input_media=str(cohere_env), output_subtitle=str(out), clean_enabled=False
    )
    result = MediaPipeline().run(config)
    assert result.success
    assert out.read_text(encoding="utf-8") == TranscriptionService().render(
        direct, "srt"
    )
    assert _declared_transcription(
        result.transcription_result
    ) == _declared_transcription(direct)
    db = tmp_path / "pipeline.db"
    record_pipeline_result(result, config, db_path=str(db))
    expected = _expected_transcription_row(direct)
    expected["operation"] = "pipeline"
    expected["requested_provider"] = "pipeline"
    assert _only_row(db, "pipeline") == expected


# The Marian stand-in: a mirror catalogue plus a word-echo runtime, the
# same seam the P4 tests fake, so the real provider code runs.
_MARIAN_BLOBS = {
    "model.bin": b"fake-weights",
    "config.json": b"{}",
    "shared_vocabulary.txt": b"fake\nvocab\n",
    "source.spm": b"fake-source-spm",
    "target.spm": b"fake-target-spm",
}


class _Mirror:
    def __init__(self):
        self.files = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                blob = outer.files.get(self.path)
                if blob is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self):
        self._server.shutdown()


class _FakeResult:
    def __init__(self, pieces):
        self.hypotheses = [pieces]


class _FakeTranslator:
    """Word-echo translator: prefixes each unit with a marker word."""

    def __init__(self, *args, **kwargs):
        pass

    def translate_batch(self, sources, *, beam_size, max_decoding_length):
        results = []
        for pieces in sources:
            words = [piece for piece in pieces if piece != "</s>"]
            results.append(_FakeResult(["TRAD»"] + words))
        return results


class _FakeSentencePiece:
    def __init__(self, model_file=None):
        self.model_file = model_file

    def EncodeAsPieces(self, text):
        return text.split()

    def DecodePieces(self, pieces):
        return " ".join(pieces)


class _FakeSentencePieceModule:
    SentencePieceProcessor = _FakeSentencePiece


class _FakeCTranslate2:
    @staticmethod
    def get_cuda_device_count():
        return 0

    Translator = _FakeTranslator


@pytest.fixture()
def marian_env(monkeypatch, tmp_path):
    """Serve a fake en-es pair from a local mirror with a fake runtime."""
    from application.services import translation_marian as marian
    from application.services.translation_marian import MarianFile, MarianModel

    mirror = _Mirror()
    for name, blob in _MARIAN_BLOBS.items():
        mirror.files[f"/{name}"] = blob
    model = MarianModel(
        source="en",
        target="es",
        repo="mirror/fake",
        revision="0" * 40,
        files=tuple(
            MarianFile(name, hashlib.sha256(blob).hexdigest(), len(blob))
            for name, blob in _MARIAN_BLOBS.items()
        ),
    )
    monkeypatch.setitem(marian.MARIAN_MODELS, "en-es", model)
    monkeypatch.setattr(
        MarianModel, "url", lambda self, item: f"{mirror.base}/{item.name}"
    )
    monkeypatch.setenv("SRT4U_MARIAN_DIR", str(tmp_path / "marian"))
    monkeypatch.setattr(
        marian, "_load_runtime", lambda: (_FakeCTranslate2, _FakeSentencePieceModule)
    )
    marian._LOADED.clear()
    yield model
    mirror.stop()
    marian._LOADED.clear()


_INPUT_SRT = (
    "1\n00:00:00,000 --> 00:00:02,000\nHello world.\n\n"
    "2\n00:00:02,500 --> 00:00:04,500\nHow are you?\n\n"
    "3\n00:00:05,000 --> 00:00:07,000\nSee you tomorrow.\n\n"
    "4\n00:00:07,500 --> 00:00:09,500\nGood night.\n"
)


def _write_input(tmp_path, name="input.srt"):
    src = tmp_path / name
    src.write_text(_INPUT_SRT, encoding="utf-8")
    return src


def _direct_translation(src, service=None):
    service = service or SubtitleService()
    result = service.process_subtitles(
        str(src),
        do_clean=False,
        do_translate=True,
        target_language="es",
        source_language="en",
        engine="marian",
    )
    assert result.translation_metrics is not None
    assert result.translation_metrics.provider == "marian"
    return result


def _declared_translation_metrics(metrics):
    payload = metrics.to_dict()
    payload.pop("duration_ms")
    return payload


def _expected_process_row(result):
    metrics = result.translation_metrics
    return {
        "operation": "process",
        "provider": metrics.provider,
        "requested_provider": metrics.provider,
        "model": metrics.model,
        "source_language": "en",
        "target_language": "es",
        "number_of_cues": len(result.processed_items),
        "media_duration_ms": None,
        "file_format": "srt",
        "success": 1,
        "error_type": None,
    }


def test_translation_cli_matches_direct(marian_env, tmp_path, capsys):
    src = _write_input(tmp_path)
    direct = _direct_translation(src)
    out = tmp_path / "cli.srt"
    db = tmp_path / "cli.db"
    code = cli.main(
        [
            "process",
            str(src),
            "-o",
            str(out),
            "--translate",
            "--source",
            "en",
            "--target",
            "es",
            "--no-clean",
            "--format",
            "srt",
            "--stats-json",
            "--db",
            str(db),
        ]
    )
    assert code == 0
    assert out.read_text(encoding="utf-8") == direct.output_content
    stats = _stats_json(capsys.readouterr().out, "polish_applied")
    stats.pop("duration_ms")
    assert stats == _declared_translation_metrics(direct.translation_metrics)
    assert _only_row(db, "process") == _expected_process_row(direct)


def test_translation_api_process_matches_direct(
    marian_env, client, monkeypatch, tmp_path
):
    direct = _direct_translation(_write_input(tmp_path))
    db = tmp_path / "api.db"
    monkeypatch.setenv("SRT4U_HISTORY_DB", str(db))
    response = client.post(
        "/api/v1/process",
        files={"file": ("input.srt", _INPUT_SRT, "text/plain")},
        data={
            "clean": "false",
            "translate": "true",
            "source_language": "en",
            "target_language": "es",
            "provider": "marian",
            "format": "srt",
        },
    )
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "completed", job
    payload = job["result"]
    assert payload["output_content"] == direct.output_content
    metrics = payload["translation_metrics"]
    metrics.pop("duration_ms")
    assert metrics == _declared_translation_metrics(direct.translation_metrics)
    assert _only_row(db, "process") == _expected_process_row(direct)


def test_translation_api_translate_matches_direct(marian_env, client, tmp_path):
    direct = _direct_translation(_write_input(tmp_path))
    response = client.post(
        "/api/v1/translate",
        files={"file": ("input.srt", _INPUT_SRT, "text/plain")},
        data={"source_language": "en", "target_language": "es", "provider": "marian"},
    )
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "completed", job
    payload = job["result"]
    expected_text = "\n".join(item.text for item in direct.processed_items)
    assert payload["text"] == expected_text
    metrics = payload["metrics"]
    metrics.pop("duration_ms")
    assert metrics == _declared_translation_metrics(direct.translation_metrics)


def test_translation_gui_matches_direct(marian_env, qtbot, monkeypatch, tmp_path):
    from application.ui.main_window import MainWindow, ProcessWorker

    db = tmp_path / "gui.db"
    monkeypatch.setenv("SRT4U_HISTORY_DB", str(db))
    src = _write_input(tmp_path)
    direct = _direct_translation(src)
    win = MainWindow()
    qtbot.addWidget(win)
    worker = ProcessWorker(
        win.subtitle_service,
        str(src),
        False,
        True,
        target_lang="es",
        source_lang="en",
        engine="marian",
        target_format="srt",
    )
    captured = []
    worker.completed.connect(captured.append)
    worker.run()
    assert len(captured) == 1
    result = captured[0]
    assert result.output_content == direct.output_content
    assert _declared_translation_metrics(
        result.translation_metrics
    ) == _declared_translation_metrics(direct.translation_metrics)
    win.current_subtitle_path = str(src)
    win.worker = worker
    win._on_processing_completed(result)
    saved = Path(win.saved_output_path).read_text(encoding="utf-8")
    assert saved == direct.output_content
    assert _only_row(db, "process") == _expected_process_row(direct)


def test_translation_pipeline_matches_direct(marian_env, tmp_path):
    src = _write_input(tmp_path)
    direct = _direct_translation(src)
    out = tmp_path / "pipeline.srt"
    config = PipelineConfig(
        input_media=str(src),
        output_subtitle=str(out),
        clean_enabled=False,
        translation_enabled=True,
        source_language="en",
        target_language="es",
        provider="marian",
    )
    result = MediaPipeline().run(config)
    assert result.success
    assert out.read_text(encoding="utf-8") == direct.output_content
    assert _declared_translation_metrics(
        result.translation_metrics
    ) == _declared_translation_metrics(direct.translation_metrics)
    db = tmp_path / "pipeline.db"
    record_pipeline_result(result, config, db_path=str(db))
    expected = _expected_process_row(direct)
    expected["operation"] = "pipeline"
    assert _only_row(db, "pipeline") == expected


# The polish stand-in: a llama-server lookalike that appends a marker
# to every draft line and declares a CPU backend, as in the P4b tests.
_POLISH_STUB = r"""
import json, os, re, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port = int(sys.argv[sys.argv.index("--port") + 1])
sys.stderr.write("load_backend: loaded CPU backend from /stub/libggml-cpu.so\n")
sys.stderr.flush()

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/health":
            body = b"{}"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        user = payload["messages"][-1]["content"]
        drafts = re.findall(r"\[(\d+)\] draft: (.*)", user)
        lines = [f"[{number}] {draft} pulido" for number, draft in drafts]
        body = json.dumps(
            {"choices": [{"message": {"content": "\n".join(lines)}}]}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


@pytest.fixture()
def polish_env(monkeypatch, tmp_path):
    """Point the polish layer at the stub server and a dummy model."""
    stub = tmp_path / "llama-server"
    stub.write_text(f"#!/usr/bin/env python3\n{_POLISH_STUB}", encoding="utf-8")
    stub.chmod(0o755)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"stub-model")
    monkeypatch.setenv("SRT4U_LLAMA_BIN", str(stub))
    monkeypatch.setenv("SRT4U_POLISH_MODEL", str(model))
    monkeypatch.setenv("SRT4U_POLISH_DIR", str(tmp_path / "polish"))
    return tmp_path


def _polished_service():
    config = ConfigService()
    config.config["polish_enabled"] = True
    return SubtitleService(TranslationService(config))


def _direct_polished(src):
    result = _direct_translation(src, _polished_service())
    metrics = result.translation_metrics
    assert metrics.polish_applied is True
    assert metrics.polish_backend == "cpu"
    assert metrics.polish_cues == len(result.processed_items)
    return result


def test_polish_cli_matches_direct(marian_env, polish_env, tmp_path, capsys):
    src = _write_input(tmp_path)
    direct = _direct_polished(src)
    out = tmp_path / "cli.srt"
    code = cli.main(
        [
            "process",
            str(src),
            "-o",
            str(out),
            "--translate",
            "--source",
            "en",
            "--target",
            "es",
            "--no-clean",
            "--format",
            "srt",
            "--polish",
            "--stats-json",
            "--no-history",
        ]
    )
    assert code == 0
    assert out.read_text(encoding="utf-8") == direct.output_content
    stats = _stats_json(capsys.readouterr().out, "polish_applied")
    stats.pop("duration_ms")
    assert stats == _declared_translation_metrics(direct.translation_metrics)


def test_polish_pipeline_matches_direct(marian_env, polish_env, tmp_path):
    config_service = ConfigService()
    config_service.config["polish_enabled"] = True
    src = _write_input(tmp_path)
    out = tmp_path / "pipeline.srt"
    config = PipelineConfig(
        input_media=str(src),
        output_subtitle=str(out),
        clean_enabled=False,
        translation_enabled=True,
        source_language="en",
        target_language="es",
        provider="marian",
    )
    direct = _direct_polished(src)
    result = MediaPipeline(config_service).run(config)
    assert result.success
    assert out.read_text(encoding="utf-8") == direct.output_content
    assert _declared_translation_metrics(
        result.translation_metrics
    ) == _declared_translation_metrics(direct.translation_metrics)


def test_polish_api_matches_direct(marian_env, polish_env, client, tmp_path):
    config = ConfigService()
    config.set("polish_enabled", True)
    config.save()
    direct = _direct_polished(_write_input(tmp_path))
    response = client.post(
        "/api/v1/process",
        files={"file": ("input.srt", _INPUT_SRT, "text/plain")},
        data={
            "clean": "false",
            "translate": "true",
            "source_language": "en",
            "target_language": "es",
            "provider": "marian",
            "format": "srt",
        },
    )
    assert response.status_code == 202
    job = _wait_job(client, response.json()["job_id"])
    assert job["status"] == "completed", job
    payload = job["result"]
    assert payload["output_content"] == direct.output_content
    metrics = payload["translation_metrics"]
    metrics.pop("duration_ms")
    assert metrics == _declared_translation_metrics(direct.translation_metrics)


def test_polish_gui_matches_direct(marian_env, polish_env, qtbot, tmp_path):
    from application.ui.main_window import MainWindow, ProcessWorker

    src = _write_input(tmp_path)
    direct = _direct_polished(src)
    win = MainWindow()
    qtbot.addWidget(win)
    win.config_service.config["polish_enabled"] = True
    worker = ProcessWorker(
        win.subtitle_service,
        str(src),
        False,
        True,
        target_lang="es",
        source_lang="en",
        engine="marian",
        target_format="srt",
    )
    captured = []
    worker.completed.connect(captured.append)
    worker.run()
    assert len(captured) == 1
    assert captured[0].output_content == direct.output_content
    assert _declared_translation_metrics(
        captured[0].translation_metrics
    ) == _declared_translation_metrics(direct.translation_metrics)


_SPAM_SRT = (
    "1\n00:00:00,000 --> 00:00:02,000\nHello world.\n\n"
    "2\n00:00:02,500 --> 00:00:04,500\n"
    "Downloaded from www.example.com - enjoy!\n\n"
    "3\n00:00:05,000 --> 00:00:07,000\nSee you tomorrow.\n"
)


def _clean_only(service, src):
    return service.process_subtitles(str(src), do_clean=True, do_translate=False)


def test_distribution_engine_and_python_agree(monkeypatch, tmp_path):
    src = tmp_path / "spam.srt"
    src.write_text(_SPAM_SRT, encoding="utf-8")
    monkeypatch.setenv("SRT4U_ENGINE", "/nonexistent/srt4u-engine")
    python_service = SubtitleService()
    python_result = _clean_only(python_service, src)
    assert python_service.last_engine_used is False
    monkeypatch.delenv("SRT4U_ENGINE")
    ambient_service = SubtitleService()
    ambient_result = _clean_only(ambient_service, src)
    assert ambient_result.output_content == python_result.output_content
    assert ambient_result.stats.deleted_lines == python_result.stats.deleted_lines
    if engine_client.find_engine() is not None:
        # The ambient run really took the engine route, not a silent
        # fallback, so the equality above certifies both distributions.
        assert ambient_service.last_engine_used is True


def test_distribution_cli_agrees_across_engine_modes(monkeypatch, tmp_path):
    src = tmp_path / "input.srt"
    src.write_text(_SPAM_SRT, encoding="utf-8")
    outputs = []
    for label, engine in (("python", "/nonexistent/srt4u-engine"), ("ambient", None)):
        if engine is None:
            monkeypatch.delenv("SRT4U_ENGINE", raising=False)
        else:
            monkeypatch.setenv("SRT4U_ENGINE", engine)
        out = tmp_path / f"{label}.srt"
        code = cli.main(
            ["process", str(src), "-o", str(out), "--clean", "--no-history"]
        )
        assert code == 0
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]
