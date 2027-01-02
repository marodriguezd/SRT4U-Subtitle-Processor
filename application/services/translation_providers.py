"""Provider contract, normalized errors and registry for translation backends."""

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from ..logging_setup import get_logger
from .config_service import ConfigService

logger = get_logger("translation")


class TranslationProviderError(Exception):
    """Base error exposed to the translation coordinator; never contains credentials."""

    error_type = "unknown"
    retryable = False

    def __init__(self, message: str, *, retry_count: int = 0) -> None:
        super().__init__(message)
        self.retry_count = retry_count


class ProviderConfigurationError(TranslationProviderError):
    error_type = "configuration"


class ProviderAuthenticationError(TranslationProviderError):
    error_type = "authentication"


class ProviderRateLimitError(TranslationProviderError):
    error_type = "rate_limit"
    retryable = True


class ProviderTimeoutError(TranslationProviderError):
    error_type = "timeout"
    retryable = True


class ProviderNetworkError(TranslationProviderError):
    error_type = "network"
    retryable = True


class ProviderResponseError(TranslationProviderError):
    error_type = "invalid_response"


class ProviderUnknownError(TranslationProviderError):
    error_type = "unknown"


class TranslationProvider(ABC):
    """Provider contract independent of a specific translation backend."""

    name = "provider"
    model: Optional[str] = None

    @abstractmethod
    def translate(
        self,
        text: str,
        source_language: str,
        target_language: str,
        *,
        context: Optional[str] = None,
    ) -> str:
        """Translate one text, raising a normalized provider exception on failure."""

    def translate_detailed(
        self,
        text: str,
        source_language: str,
        target_language: str,
        *,
        context: Optional[str] = None,
    ) -> "ProviderResponse":
        return ProviderResponse(
            text=self.translate(
                text, source_language, target_language, context=context
            ),
            model=self.model,
        )

    # Group-capable providers (Marian) override this to translate a whole
    # cue list with sentence-unit context; the default stays cue by cue.
    supports_groups = False

    def translate_group(
        self,
        texts: List[str],
        source_language: str,
        target_language: str,
        *,
        progress_callback: Optional[Callable[[str, object], None]] = None,
    ) -> List[str]:
        """Translate a list of texts, one result per input, in order."""
        return [
            self.translate(text, source_language, target_language) for text in texts
        ]


@dataclass
class ProviderResponse:
    """Translation payload plus optional provider-reported usage metadata."""

    text: str
    model: Optional[str] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    estimated_cost: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ProviderRegistry:
    """Small extensible registry; aliases resolve to the same provider factory."""

    _factories: Dict[str, Callable[..., TranslationProvider]] = {}

    @classmethod
    def register(
        cls,
        name: str,
        factory: Callable[..., TranslationProvider],
        *,
        aliases: Iterable[str] = (),
        replace: bool = False,
    ) -> None:
        if not callable(factory):
            raise TypeError("provider factory must be callable")
        names = (name, *aliases)
        normalized = tuple(cls._normalize(value) for value in names)
        if any(not value for value in normalized):
            raise ProviderConfigurationError("names and aliases cannot be empty")
        if any(value in cls._factories for value in normalized) and not replace:
            raise ValueError(f"provider already registered: {name}")
        for value in normalized:
            cls._factories[value] = factory

    @classmethod
    def get(
        cls, name: str, config_service: Optional[ConfigService] = None
    ) -> TranslationProvider:
        normalized = cls._normalize(name)
        try:
            factory = cls._factories[normalized]
        except KeyError as exc:
            raise ProviderConfigurationError(f"unsupported provider: {name}") from exc
        provider = factory(config_service=config_service)
        if not isinstance(provider, TranslationProvider):
            raise ProviderConfigurationError(
                f"factory '{name}' did not return a valid TranslationProvider"
            )
        return provider

    @classmethod
    def names(cls) -> Tuple[str, ...]:
        return tuple(sorted(cls._factories))

    @staticmethod
    def _normalize(name: str) -> str:
        if not isinstance(name, str) or not name.strip():
            raise ProviderConfigurationError("the provider name is required")
        return name.strip().casefold()
