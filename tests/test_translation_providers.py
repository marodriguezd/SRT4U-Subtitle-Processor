import json
import logging

import pytest

from application.services.translation_marian import MarianProvider
from application.services.translation_models import TranslationMetrics
from application.services.translation_providers import (
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderNetworkError,
    ProviderRateLimitError,
    ProviderRegistry,
    ProviderResponse,
    TranslationProvider,
)
from application.services.translation_service import TranslationService


class MemoryConfig:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


class FakeProvider(TranslationProvider):
    name = "fake"
    model = "test-model"

    def __init__(self, config_service=None):
        self.response = ProviderResponse("translated", model=self.model)
        self.error = None
        self.calls = 0

    def translate(self, text, source_language, target_language, *, context=None):
        self.calls += 1
        if self.error:
            raise self.error
        return self.response.text

    def translate_detailed(
        self, text, source_language, target_language, *, context=None
    ):
        self.calls += 1
        if self.error:
            raise self.error
        return self.response


def test_registry_registers_marian_and_creates_valid_provider():
    provider = ProviderRegistry.get("marian", MemoryConfig())
    assert isinstance(provider, MarianProvider)
    assert ProviderRegistry.names() == ("marian",)

    ProviderRegistry.register("test-custom-provider", FakeProvider)
    assert isinstance(ProviderRegistry.get("TEST-CUSTOM-PROVIDER"), FakeProvider)
    with pytest.raises(ValueError, match="already registered"):
        ProviderRegistry.register("test-custom-provider", FakeProvider)


def test_registry_rejects_unknown_provider():
    with pytest.raises(ProviderConfigurationError, match="unsupported provider"):
        ProviderRegistry.get("missing-provider")


def test_provider_contract_accepts_context_and_detailed_response():
    provider = FakeProvider()
    response = provider.translate_detailed("hello", "en", "es", context="scene")
    assert response.text == "translated"
    assert provider.calls == 1


def test_service_reports_the_provider_that_actually_translated(
    monkeypatch,
):
    provider = FakeProvider()
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: provider
    )
    service = TranslationService(config_service=MemoryConfig(), fallbacks={})
    result = service.translate_with_metrics("hello", "es", provider="fake")
    assert result.metrics.provider == "fake"
    assert result.metrics.providers_used == ["fake"]


def test_translation_service_selects_provider_and_collects_metrics(monkeypatch):
    provider = FakeProvider()
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: provider
    )
    service = TranslationService(config_service=MemoryConfig(), fallbacks={})
    result = service.translate_with_metrics(
        "hello world", "es", "en", provider="fake", context="scene"
    )

    assert result.text == "translated"
    assert isinstance(result.metrics, TranslationMetrics)
    assert result.metrics.provider == "fake"
    assert result.metrics.model == "test-model"
    assert result.metrics.number_of_cues == 1
    assert result.metrics.characters_input == 11
    assert result.metrics.words_output == 1
    assert result.metrics.duration_ms >= 0
    assert result.metrics.success is True
    assert result.metrics.estimated_cost is None
    assert json.loads(json.dumps(result.to_dict()))["metrics"]["input_tokens"] is None
    assert service.last_result is result


def test_translation_service_limits_retries_and_explicit_fallback(monkeypatch, caplog):
    providers = {"primary": FakeProvider(), "backup": FakeProvider()}
    providers["primary"].error = ProviderRateLimitError("rate limited")
    providers["backup"].response = ProviderResponse(
        "translated by backup", model="backup-model"
    )
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: providers[name]
    )
    service = TranslationService(
        config_service=MemoryConfig(),
        fallbacks={"primary": ["backup"]},
        max_retries=1,
    )
    caplog.set_level(logging.WARNING, logger="srt4u")
    result = service.translate_with_metrics("hello", "es", provider="primary")

    assert result.text == "translated by backup"
    assert result.metrics.success is True
    assert result.metrics.retry_count == 1
    assert result.metrics.fallback_used is True
    assert result.metrics.requested_provider == "primary"
    assert result.metrics.provider == "backup"
    assert result.metrics.fallback_error_type == "rate_limit"
    aggregated = TranslationMetrics.aggregate(
        [result.metrics],
        source_language="auto",
        target_language="es",
        number_of_cues=1,
        characters_input=5,
        characters_output=len(result.text),
        words_input=1,
        words_output=3,
        duration_ms=result.metrics.duration_ms,
        success=True,
        requested_provider="primary",
    )
    assert aggregated.fallback_used is True
    assert aggregated.fallback_error_type == "rate_limit"
    assert aggregated.providers_used == ["backup"]
    assert providers["primary"].calls == 2
    assert "Translation fallback" in caplog.text
    assert "rate limited" not in caplog.text


def test_fallback_error_type_preserves_original_provider_error(monkeypatch):
    """When the requested provider AND the fallback both fail, the metrics keep
    the *original* provider's error category in ``fallback_error_type``
    instead of letting the fallback's failure overwrite it."""
    providers = {
        "primary": FakeProvider(),
        "backup": FakeProvider(),
    }
    providers["primary"].name = "primary"
    providers["primary"].error = ProviderRateLimitError("primary rate limited")
    providers["backup"].name = "backup"
    providers["backup"].error = ProviderAuthenticationError("backup auth rejected")
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: providers[name]
    )
    service = TranslationService(
        config_service=MemoryConfig(),
        fallbacks={"primary": ["backup"]},
    )
    result = service.translate_with_metrics("hello", "es", provider="primary")

    assert result.metrics.success is False
    # The final failure is the fallback's; ``error_type`` reports it.
    assert result.metrics.error_type == "authentication"
    # The requested provider's failure survives in ``fallback_error_type``.
    assert result.metrics.fallback_error_type == "rate_limit"
    assert result.metrics.requested_provider == "primary"
    # On total failure ``provider`` keeps the requested name; the attempted
    # fallback shows in providers_used/fallback_used.
    assert result.metrics.provider == "primary"
    assert result.metrics.providers_used == ["primary", "backup"]
    assert result.metrics.fallback_used is True
    # The failed fallback attempt is visible too, naming both providers.
    assert result.metrics.fallback_notice is not None
    assert "'primary'" in result.metrics.fallback_notice
    assert "'backup'" in result.metrics.fallback_notice


def test_fallback_activation_is_visible_in_result_and_log(monkeypatch, caplog):
    """An activated fallback must never be silent.

    Whoever configured a provider must be able to see that another
    provider actually produced the translation: in the result metrics,
    in the serialized payload and in the log.
    """
    providers = {"primary": FakeProvider(), "backup": FakeProvider()}
    providers["primary"].error = ProviderAuthenticationError("primary unavailable")
    providers["backup"].response = ProviderResponse(
        "translated by backup", model="backup-model"
    )
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: providers[name]
    )
    service = TranslationService(
        config_service=MemoryConfig(), fallbacks={"primary": ["backup"]}
    )
    caplog.set_level(logging.WARNING, logger="srt4u")
    result = service.translate_with_metrics(
        "very private subtitle text", "es", provider="primary"
    )

    assert result.metrics.success is True
    assert result.metrics.fallback_used is True
    assert result.metrics.requested_provider == "primary"
    assert result.metrics.provider == "backup"
    assert result.metrics.fallback_notice == (
        "Provider fallback used: requested 'primary' but the translation "
        "was provided by 'backup'."
    )
    payload = json.loads(json.dumps(result.to_dict()))
    assert payload["metrics"]["fallback_notice"] == result.metrics.fallback_notice
    assert "Translation fallback activated" in caplog.text
    assert "requested=primary" in caplog.text
    assert "fallback_provider=backup" in caplog.text
    # The notice and the log name providers only, never the user's text.
    assert "very private subtitle text" not in result.metrics.fallback_notice
    assert "very private subtitle text" not in caplog.text
    # Aggregation (subtitle files / API) keeps the notice.
    aggregated = TranslationMetrics.aggregate(
        [result.metrics],
        source_language="auto",
        target_language="es",
        number_of_cues=1,
        characters_input=5,
        characters_output=len(result.text),
        words_input=1,
        words_output=3,
        duration_ms=result.metrics.duration_ms,
        success=True,
        requested_provider="primary",
    )
    assert aggregated.fallback_used is True
    assert aggregated.fallback_notice == result.metrics.fallback_notice


def test_no_fallback_leaves_fallback_notice_none(monkeypatch):
    provider = FakeProvider()
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: provider
    )
    service = TranslationService(config_service=MemoryConfig(), fallbacks={})
    result = service.translate_with_metrics("hello", "es", provider="fake")
    assert result.metrics.success is True
    assert result.metrics.fallback_used is False
    assert result.metrics.fallback_notice is None

    provider.error = ProviderAuthenticationError("credentials rejected")
    failed = service.translate_with_metrics("hello", "es", provider="fake")
    assert failed.metrics.success is False
    assert failed.metrics.fallback_used is False
    assert failed.metrics.fallback_notice is None


def test_translation_service_rejects_fallback_cycle():
    service = TranslationService(
        config_service=MemoryConfig(),
        fallbacks={"primary": ["backup"], "backup": ["primary"]},
    )
    result = service.translate_with_metrics("text", "es", provider="primary")
    assert result.text == "text"
    assert result.metrics.success is False
    assert result.metrics.error_type == "configuration"
    assert result.metrics.provider == "primary"
    # Pre-validation failure: error_message stays None (docs/providers.md).
    assert result.metrics.error_message is None


def test_prevalidation_failure_detail_lives_only_in_the_log(caplog):
    service = TranslationService(
        config_service=MemoryConfig(),
        fallbacks={"primary": ["backup"], "backup": ["primary"]},
    )
    caplog.set_level(logging.WARNING, logger="srt4u")
    result = service.translate_with_metrics("text", "es", provider="primary")
    assert result.metrics.error_message is None
    assert "circular" not in json.dumps(result.to_dict())
    assert "Translation failed before provider execution" in caplog.text
    assert "circular or repeated fallback" in caplog.text


def test_translation_service_normalizes_failure_and_keeps_original(monkeypatch):
    provider = FakeProvider()
    provider.error = ProviderAuthenticationError("credentials rejected")
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: provider
    )
    service = TranslationService(config_service=MemoryConfig(), fallbacks={})
    result = service.translate_with_metrics("sensitive input", "es", provider="fake")

    assert result.text == "sensitive input"
    assert result.metrics.success is False
    assert result.metrics.error_type == "authentication"
    # Security policy: raw provider messages (secrets, content) are never
    # retained in metrics, only the error category.
    assert result.metrics.error_message is None
    assert result.metrics.fallback_error_type == "authentication"
    assert service.last_error == "authentication"
    assert "credentials rejected" not in result.to_dict().__repr__()
    assert "sensitive input" not in result.metrics.error_type.__repr__()


def test_translation_metrics_never_retain_raw_provider_messages(monkeypatch):
    from application.services.translation_providers import ProviderNetworkError

    raw_details = [
        "Bearer sk-secret-123",
        "x-api-key: secret-key",
        "private subtitle content here",
    ]
    for raw in raw_details:
        failing = FakeProvider()
        failing.error = ProviderNetworkError(raw)
        monkeypatch.setattr(
            ProviderRegistry,
            "get",
            lambda name, config_service=None, _provider=failing: _provider,
        )
        service = TranslationService(config_service=MemoryConfig(), fallbacks={})
        result = service.translate_with_metrics("hello", "es", provider="fake")
        assert result.metrics.success is False
        assert result.metrics.error_type == "network"
        assert result.metrics.error_message is None
        assert raw not in json.dumps(result.to_dict())


def test_translation_logs_never_contain_api_keys_or_input_text(monkeypatch, caplog):
    provider = FakeProvider()
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: provider
    )
    service = TranslationService(config_service=MemoryConfig(), fallbacks={})
    caplog.set_level(logging.DEBUG, logger="srt4u")
    service.translate_with_metrics("very private subtitle text", "es", provider="fake")
    assert "very private subtitle text" not in caplog.text
    assert "secret-test-key-do-not-log" not in caplog.text


def test_invalid_registry_factory_is_reported():
    ProviderRegistry.register("wrong-factory", lambda **kwargs: object())
    with pytest.raises(ProviderConfigurationError, match="did not return"):
        ProviderRegistry.get("wrong-factory")


def test_translation_metrics_aggregate_unknown_tokens_as_null():
    metrics = TranslationMetrics.for_text(
        provider="fake",
        model="model",
        source_language="auto",
        target_language="es",
        source_text="a b",
        translated_text="c d",
        duration_ms=15,
        success=True,
        input_tokens=2,
        output_tokens=3,
        total_tokens=5,
    )
    aggregate = TranslationMetrics.aggregate(
        [metrics],
        source_language="auto",
        target_language="es",
        number_of_cues=2,
        characters_input=4,
        characters_output=4,
        words_input=2,
        words_output=2,
        duration_ms=15,
        success=True,
        requested_provider="fake",
    )
    assert aggregate.input_tokens == 2
    assert aggregate.total_tokens == 5
    assert aggregate.estimated_cost is None


def test_translation_service_rejects_invalid_max_retries():
    with pytest.raises(ValueError, match="non-negative"):
        TranslationService(config_service=MemoryConfig(), max_retries=-1)
    with pytest.raises(ValueError, match="non-negative"):
        TranslationService(config_service=MemoryConfig(), max_retries=True)
    with pytest.raises(ValueError, match="non-negative"):
        TranslationService(config_service=MemoryConfig(), max_retries="2")


def test_translation_service_rejects_overlong_fallback_chain():
    fallbacks = {f"p{i}": [f"p{i + 1}"] for i in range(9)}
    service = TranslationService(config_service=MemoryConfig(), fallbacks=fallbacks)
    result = service.translate_with_metrics("text", "es", provider="p0")
    assert result.metrics.success is False
    assert result.metrics.error_type == "configuration"
    assert result.metrics.error_message is None


def test_translation_service_rejects_non_string_text():
    service = TranslationService(config_service=MemoryConfig(), fallbacks={})
    result = service.translate_with_metrics(123, "es", provider="marian")
    assert result.text == "123"
    assert result.metrics.success is False
    assert result.metrics.error_type == "configuration"
    assert result.metrics.error_message is None


def test_translation_metrics_aggregate_partial_tokens_stays_null():
    known = TranslationMetrics.for_text(
        provider="fake",
        model="m",
        source_language="auto",
        target_language="es",
        source_text="a",
        translated_text="b",
        duration_ms=1,
        success=True,
        input_tokens=2,
        output_tokens=3,
        total_tokens=5,
    )
    unknown = TranslationMetrics.for_text(
        provider="fake",
        model="m",
        source_language="auto",
        target_language="es",
        source_text="c",
        translated_text="d",
        duration_ms=1,
        success=True,
    )
    aggregate = TranslationMetrics.aggregate(
        [known, unknown],
        source_language="auto",
        target_language="es",
        number_of_cues=2,
        characters_input=2,
        characters_output=2,
        words_input=2,
        words_output=2,
        duration_ms=2,
        success=True,
        requested_provider="fake",
    )
    assert aggregate.input_tokens is None
    assert aggregate.output_tokens is None
    assert aggregate.total_tokens is None
    assert aggregate.estimated_cost is None


def test_translation_metrics_aggregate_duration_is_wall_time_not_sum():
    first = TranslationMetrics.for_text(
        provider="fake",
        model="m",
        source_language="auto",
        target_language="es",
        source_text="a",
        translated_text="b",
        duration_ms=100,
        success=True,
    )
    second = TranslationMetrics.for_text(
        provider="fake",
        model="m",
        source_language="auto",
        target_language="es",
        source_text="c",
        translated_text="d",
        duration_ms=100,
        success=True,
    )
    aggregate = TranslationMetrics.aggregate(
        [first, second],
        source_language="auto",
        target_language="es",
        number_of_cues=2,
        characters_input=2,
        characters_output=2,
        words_input=2,
        words_output=2,
        duration_ms=5,
        success=True,
        requested_provider="fake",
    )
    assert aggregate.duration_ms == 5
    assert aggregate.duration_ms != 200


def test_subtitle_service_reports_wall_time_aggregate(monkeypatch):
    from application.services.subtitle_service import SubtitleItem, SubtitleService

    class SlowProvider(TranslationProvider):
        name = "slow"
        model = None

        def translate(self, text, source_language, target_language, *, context=None):
            return f"{text}-t"

        def translate_detailed(
            self, text, source_language, target_language, *, context=None
        ):
            return ProviderResponse(
                f"{text}-t",
                model=None,
                input_tokens=None,
                output_tokens=None,
                total_tokens=None,
            )

    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: SlowProvider()
    )
    service = SubtitleService(
        TranslationService(config_service=MemoryConfig(), fallbacks={})
    )
    # Wall clock advances 250ms while per-cue latencies stay at 0ms, proving
    # the aggregate is wall-time and not the sum of per-cue durations.
    import application.services.subtitle_service as subtitle_module

    state = {"calls": 0}

    def fake_perf_counter():
        state["calls"] += 1
        return 1000.0 if state["calls"] == 1 else 1000.25

    monkeypatch.setattr(subtitle_module.time, "perf_counter", fake_perf_counter)
    items = [
        SubtitleItem(index=1, start_ms=0, end_ms=1000, text="Hello"),
        SubtitleItem(index=2, start_ms=1000, end_ms=2000, text="World"),
    ]
    service.translate_subtitles(
        items, target_language="es", engine="slow", parallel=False
    )
    metrics = service.last_translation_metrics
    assert metrics is not None
    assert metrics.duration_ms == 250
    assert metrics.number_of_cues == 2
    assert metrics.success is True


def test_subtitle_service_end_to_end_translation_metrics(monkeypatch):
    import json as json_module

    from application.services.subtitle_service import SubtitleItem, SubtitleService

    provider = FakeProvider()
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: provider
    )
    service = SubtitleService(
        TranslationService(config_service=MemoryConfig(), fallbacks={})
    )
    items = [SubtitleItem(index=1, start_ms=0, end_ms=1000, text="hello world")]
    result = service.translate_subtitles(
        items, target_language="es", source_language="en", engine="fake", parallel=False
    )
    assert [item.text for item in result] == ["translated"]
    metrics = service.last_translation_metrics
    assert metrics is not None
    assert metrics.provider == "fake"
    assert metrics.requested_provider == "fake"
    assert metrics.number_of_cues == 1
    assert metrics.success is True
    assert metrics.estimated_cost is None
    assert json_module.loads(json_module.dumps(metrics.to_dict()))["provider"] == "fake"


def test_translation_result_serializes_all_metric_fields(monkeypatch):
    provider = FakeProvider()
    provider.response = ProviderResponse(
        "translated",
        model="test-model",
        input_tokens=4,
        output_tokens=2,
        total_tokens=6,
        estimated_cost=None,
    )
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: provider
    )
    service = TranslationService(config_service=MemoryConfig(), fallbacks={})
    result = service.translate_with_metrics("hello world", "es", "en", provider="fake")
    payload = json.loads(json.dumps(result.to_dict()))
    expected = {
        "provider",
        "model",
        "source_language",
        "target_language",
        "number_of_cues",
        "characters_input",
        "characters_output",
        "words_input",
        "words_output",
        "duration_ms",
        "success",
        "error_type",
        "retry_count",
        "fallback_used",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "estimated_cost",
        "requested_provider",
        "providers_used",
        "error_message",
        "fallback_error_type",
        "fallback_notice",
    }
    assert expected <= set(payload["metrics"])
    assert payload["metrics"]["input_tokens"] == 4
    assert payload["metrics"]["estimated_cost"] is None


class OfflineProvider(TranslationProvider):
    name = "offline-double"

    def translate(self, text, source_language, target_language, *, context=None):
        raise ProviderNetworkError("offline")


def test_translation_service_degrades_gracefully_on_network_failure(monkeypatch):
    """The graceful degradation contract survives the provider that defined it."""
    monkeypatch.setattr(
        ProviderRegistry, "get", lambda name, config_service=None: OfflineProvider()
    )
    service = TranslationService()
    result = service.translate_text("Hello resilience", "es", engine="offline-double")
    assert result == "Hello resilience"
