"""Contract tests for the local Marian translation route (P4).

Everything here is deterministic: model downloads run against a local
HTTP mirror with a tiny fake catalogue entry, and inference runs against
a fake runtime seam (word-echo translator), so the suite never downloads
a real model and never needs the network.
"""

import hashlib
import inspect
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from application.services import translation_marian as marian
from application.services.config_service import ConfigService
from application.services.subtitle_service import SubtitleItem, SubtitleService
from application.services.translation_marian import (
    MarianFile,
    MarianModel,
    MarianProvider,
    distribute_translation,
    form_units,
    resolve_model,
)
from application.services.translation_providers import (
    ProviderConfigurationError,
    ProviderResponseError,
)
from application.services.translation_service import TranslationService

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")

EXPECTED_PAIRS = {
    "en-es",
    "en-de",
    "en-fr",
    "en-it",
    "en-zh",
    "en-ru",
    "es-en",
    "es-de",
    "es-fr",
    "es-it",
    "es-ru",
    "de-en",
    "de-es",
    "de-fr",
    "de-it",
    "fr-en",
    "fr-es",
    "fr-de",
    "fr-ru",
    "it-en",
    "ja-en",
    "ko-en",
    "zh-en",
    "ru-en",
}


def test_marian_catalogue_is_complete_and_well_formed():
    assert set(marian.MARIAN_MODELS) == EXPECTED_PAIRS
    assert len(marian.MARIAN_MODELS) == 24
    for pair, model in marian.MARIAN_MODELS.items():
        assert model.pair == pair
        assert model.model_id == f"opus-mt-{pair}"
        assert _HEX40.match(model.revision), pair
        names = [item.name for item in model.files]
        assert "model.bin" in names
        assert "config.json" in names
        assert "source.spm" in names
        assert "target.spm" in names
        assert any("vocabulary" in name for name in names), pair
        assert len(names) == 5, pair
        for item in model.files:
            assert _HEX64.match(item.sha256), (pair, item.name)
            assert item.size_bytes > 0, (pair, item.name)
        assert model.size_bytes > 100_000_000, pair


def test_resolve_model_rejects_auto_and_unknown_pair():
    with pytest.raises(ProviderConfigurationError):
        resolve_model("auto", "es")
    with pytest.raises(ProviderConfigurationError) as excinfo:
        resolve_model("pt", "en")
    # The error names what IS supported, so the gap is actionable.
    assert "en-es" in str(excinfo.value)
    assert resolve_model("en", "zh-CN").pair == "en-zh"
    assert resolve_model("es-ES", "en").pair == "es-en"


def test_form_units_respects_sentence_ends_and_cap():
    texts = ["Hello world", "this is one", "sentence.", "Next one", "more text", "end."]
    assert form_units(texts, 1) == [[0], [1], [2], [3], [4], [5]]
    assert form_units(texts, 2) == [[0, 1], [2], [3, 4], [5]]
    assert form_units(texts, 3) == [[0, 1, 2], [3, 4, 5]]
    # A sentence end closes the unit even below the cap.
    assert form_units(["One.", "Two", "Three"], 3) == [[0], [1, 2]]
    assert form_units([], 3) == []


def test_distribute_translation_proportional_and_never_empty():
    parts = distribute_translation(
        "uno dos tres cuatro cinco seis",
        ["one two three", "four five six"],
        "es",
    )
    assert parts is not None
    assert len(parts) == 2 and all(parts)
    assert " ".join(parts) == "uno dos tres cuatro cinco seis"
    # Fewer translated words than cues cannot fill every cue.
    assert distribute_translation("uno", ["one", "two"], "es") is None
    # Unspaced targets split by characters, still one part per cue.
    zh_parts = distribute_translation("你好世界你好", ["hello world", "again"], "zh")
    assert zh_parts is not None and len(zh_parts) == 2 and all(zh_parts)
    assert "".join(zh_parts) == "你好世界你好"


class _Mirror:
    """Local HTTP mirror for pinned downloads (the Cohere tests' idiom)."""

    def __init__(self):
        self.files = {}
        self.hits = {}
        mirror = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                mirror.hits[self.path] = mirror.hits.get(self.path, 0) + 1
                data = mirror.files.get(self.path)
                if data is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def mirror():
    server = _Mirror()
    yield server
    server.stop()


_FAKE_BLOBS = {
    "model.bin": b"fake-weights",
    "config.json": b"{}",
    "shared_vocabulary.txt": b"fake\nvocab\n",
    "source.spm": b"fake-source-spm",
    "target.spm": b"fake-target-spm",
}


def _fake_model() -> MarianModel:
    return MarianModel(
        source="en",
        target="es",
        repo="mirror/fake",
        revision="0" * 40,
        files=tuple(
            MarianFile(name, hashlib.sha256(blob).hexdigest(), len(blob))
            for name, blob in _FAKE_BLOBS.items()
        ),
    )


@pytest.fixture()
def fake_catalogue(mirror, monkeypatch, tmp_path):
    """A tiny fake pair served by the mirror, models rooted in tmp_path."""
    for name, blob in _FAKE_BLOBS.items():
        mirror.files[f"/{name}"] = blob
    model = _fake_model()
    monkeypatch.setitem(marian.MARIAN_MODELS, "en-es", model)
    monkeypatch.setattr(
        MarianModel, "url", lambda self, item: f"{mirror.base}/{item.name}"
    )
    monkeypatch.setenv("SRT4U_MARIAN_DIR", str(tmp_path / "marian"))
    marian._LOADED.clear()
    return model


def test_marian_acquisition_verifies_hash_and_caches(mirror, fake_catalogue):
    provider = MarianProvider()
    root = provider._ensure_model(fake_catalogue, None)
    for name, blob in _FAKE_BLOBS.items():
        assert (root / name).read_bytes() == blob
        assert mirror.hits[f"/{name}"] == 1
    marker = json.loads((root / "install.json").read_text(encoding="utf-8"))
    assert marker["repo"] == "mirror/fake"
    assert (
        marker["files"]["model.bin"]
        == hashlib.sha256(_FAKE_BLOBS["model.bin"]).hexdigest()
    )
    # Second call: the verified cache is accepted, nothing re-downloads.
    assert provider._ensure_model(fake_catalogue, None) == root
    for name in _FAKE_BLOBS:
        assert mirror.hits[f"/{name}"] == 1


def test_marian_cache_rejects_a_corrupted_model(mirror, fake_catalogue):
    provider = MarianProvider()
    root = provider._ensure_model(fake_catalogue, None)
    cached = root / "model.bin"
    # Right size, wrong bytes: size alone must not validate the cache.
    cached.write_bytes(b"X" * len(_FAKE_BLOBS["model.bin"]))
    assert provider._ensure_model(fake_catalogue, None) == root
    assert cached.read_bytes() == _FAKE_BLOBS["model.bin"]
    assert mirror.hits["/model.bin"] == 2


def test_marian_download_with_wrong_hash_is_discarded(mirror, monkeypatch, tmp_path):
    mirror.files["/model.bin"] = b"tampered-weights"
    for name, blob in _FAKE_BLOBS.items():
        mirror.files.setdefault(f"/{name}", blob)
    model = _fake_model()
    monkeypatch.setattr(
        MarianModel, "url", lambda self, item: f"{mirror.base}/{item.name}"
    )
    monkeypatch.setenv("SRT4U_MARIAN_DIR", str(tmp_path / "marian"))
    provider = MarianProvider()
    with pytest.raises(ProviderResponseError):
        provider._ensure_model(model, None)
    root = marian.marian_dir() / "models" / "en-es"
    assert not (root / "model.bin").exists()
    assert not (root / "install.json").exists()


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


class _FakeCTranslate2:
    @staticmethod
    def get_cuda_device_count():
        return 0

    Translator = _FakeTranslator


@pytest.fixture()
def fake_runtime(fake_catalogue, monkeypatch):
    monkeypatch.setattr(
        marian, "_load_runtime", lambda: (_FakeCTranslate2, _FakeSentencePieceModule)
    )
    return fake_catalogue


class _FakeSentencePieceModule:
    SentencePieceProcessor = _FakeSentencePiece


def test_translate_group_identity_when_source_equals_target(monkeypatch):
    def forbidden():  # pragma: no cover - identity must not touch the runtime
        raise AssertionError("identity path must not load the runtime")

    monkeypatch.setattr(marian, "_load_runtime", forbidden)
    provider = MarianProvider()
    assert provider.translate_group(["Hola mundo"], "es", "es") == ["Hola mundo"]
    assert provider.translate_group(["Hello"], "en", "en-US") == ["Hello"]


def test_translate_group_uses_units_and_fills_every_cue(fake_runtime):
    provider = MarianProvider(_UnitConfig(3))
    texts = ["Hello world", "this is one", "sentence.", "Another one."]
    outputs = provider.translate_group(texts, "en", "es")
    assert len(outputs) == len(texts)
    assert all(text.strip() for text in outputs)
    assert outputs[0].startswith("TRAD»")
    assert "Hello" in outputs[0]
    assert provider.device == "cpu"
    assert provider.compute_type == "int8"
    assert provider.model == "opus-mt-en-es"


def test_translate_group_empty_cues_keep_their_empty_slot(fake_runtime):
    provider = MarianProvider(_UnitConfig(3))
    texts = ["Hello world", "", "   ", "Another one."]
    outputs = provider.translate_group(texts, "en", "es")
    assert len(outputs) == len(texts)
    # An empty cue never receives a slice of a neighbour's translation.
    assert outputs[1] == ""
    assert outputs[2] == ""
    assert outputs[0].strip() and outputs[3].strip()
    assert provider.translate_group(["", ""], "en", "es") == ["", ""]


class _UnitConfig:
    def __init__(self, unit_size):
        self._values = {"marian_unit_size": unit_size}

    def get(self, key, default=None):
        return self._values.get(key, default)


def test_missing_runtime_is_a_configuration_error(monkeypatch):
    real_import = (
        __builtins__["__import__"]
        if isinstance(__builtins__, dict)
        else __builtins__.__import__
    )

    def blocked(name, *args, **kwargs):
        if name in {"ctranslate2", "sentencepiece"}:
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", blocked)
    with pytest.raises(ProviderConfigurationError):
        marian._load_runtime()


def test_translate_batch_uses_the_group_path(fake_runtime):
    service = TranslationService(_UnitConfig(3))
    assert service.supports_groups("marian")
    assert not service.supports_groups("missing-provider")
    texts = ["Hello world", "this is one", "sentence."]
    results = service.translate_batch(texts, "es", source_language="en")
    assert [result.metrics.success for result in results] == [True, True, True]
    assert all(result.metrics.provider == "marian" for result in results)
    assert all(result.text.strip() for result in results)
    assert results[0].text.startswith("TRAD»")
    assert service.last_result is results[-1]


def test_marian_has_no_silent_fallback(monkeypatch, fake_catalogue):
    def broken_runtime():
        raise ProviderConfigurationError("runtime missing (test double)")

    monkeypatch.setattr(marian, "_load_runtime", broken_runtime)
    assert "marian" not in TranslationService.DEFAULT_FALLBACKS
    service = TranslationService(_UnitConfig(3))
    results = service.translate_batch(["Hello"], "es", source_language="en")
    assert len(results) == 1
    assert results[0].metrics.success is False
    assert results[0].metrics.provider == "marian"
    assert results[0].metrics.fallback_used is False
    assert results[0].metrics.fallback_notice is None
    assert results[0].text == "Hello"


def test_subtitle_service_group_path_preserves_order_and_timings(fake_runtime):
    service = SubtitleService(translation_service=TranslationService(_UnitConfig(3)))
    items = [
        SubtitleItem(1, 0, 1000, "Hello world"),
        SubtitleItem(2, 1000, 2000, "this is one"),
        SubtitleItem(3, 2000, 3000, "sentence."),
        SubtitleItem(4, 3000, 4000, ""),
    ]
    translated = service.translate_subtitles(
        items, "es", source_language="en", engine="marian"
    )
    assert [item.index for item in translated] == [1, 2, 3, 4]
    assert [(item.start_ms, item.end_ms) for item in translated] == [
        (0, 1000),
        (1000, 2000),
        (2000, 3000),
        (3000, 4000),
    ]
    assert all(item.text.strip() for item in translated[:3])
    assert translated[3].text == ""
    metrics = service.last_translation_metrics
    assert metrics is not None
    assert metrics.requested_provider == "marian"
    assert "marian" in metrics.providers_used
    assert metrics.success


def test_defaults_are_marian():
    assert ConfigService.DEFAULT_CONFIG["preferred_engine"] == "marian"
    assert ConfigService.DEFAULT_CONFIG["marian_unit_size"] == 3
    assert marian.DEFAULT_UNIT_SIZE == 3
    from application.services.media_pipeline import PipelineConfig

    assert PipelineConfig(input_media="x.mp4").provider == "marian"
    assert (
        inspect.signature(TranslationService.translate_text)
        .parameters["engine"]
        .default
        == "marian"
    )
    assert (
        inspect.signature(SubtitleService.translate_subtitles)
        .parameters["engine"]
        .default
        == "marian"
    )
    assert (
        inspect.signature(SubtitleService.process_subtitles)
        .parameters["engine"]
        .default
        == "marian"
    )
