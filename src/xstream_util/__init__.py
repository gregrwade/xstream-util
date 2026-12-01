"""xstream-util: Zero-dependency IPTV CLI with pluggable stream providers."""

from .auto_cache import AutoCacheProvider
from .local_cache import LocalCacheProvider
from .models import (
    Category,
    ContentType,
    Episode,
    ShowItem,
    ShowMetadata,
    StreamLink,
)
from .provider import (
    AuthenticationError,
    CacheExpiredError,
    NotFoundError,
    ProviderError,
    StreamProvider,
    get_provider,
    list_providers,
    register_provider,
)
from .xtream import XtreamClient

__all__ = [
    "AuthenticationError",
    "AutoCacheProvider",
    "CacheExpiredError",
    "Category",
    "ContentType",
    "Episode",
    "LocalCacheProvider",
    "NotFoundError",
    "ProviderError",
    "ShowItem",
    "ShowMetadata",
    "StreamLink",
    "StreamProvider",
    "XtreamClient",
    "get_provider",
    "list_providers",
    "register_provider",
]
