from django.conf import settings
from django.utils.module_loading import import_string

from .base import (
    BaseProvider,
    InvalidTokenError,
    ProviderError,
    ProviderUnavailableError,
    RateLimitError,
    Record,
)

__all__ = [
    "BaseProvider",
    "InvalidTokenError",
    "ProviderError",
    "ProviderUnavailableError",
    "RateLimitError",
    "Record",
    "available_providers",
    "get_provider",
]


def available_providers() -> list[str]:
    return sorted(settings.EXTRACTION["PROVIDERS"])


def get_provider(name: str, token: str, **kwargs) -> BaseProvider:
    try:
        path = settings.EXTRACTION["PROVIDERS"][name]
    except KeyError as exc:
        raise ValueError(f"Unknown provider '{name}'.") from exc
    return import_string(path)(token, **kwargs)
