"""Authorized download link registry mapping URL hashes (tokens) to real URLs."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import StreamLink
from .provider import NotFoundError

DEFAULT_LINK_TTL_SECONDS = 86400.0  # 24 hours


def compute_url_token(url: str) -> str:
    """Return a deterministic short SHA-256 hash token for a download URL."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def _read_registry(registry_path: Path) -> dict[str, dict[str, Any]]:
    if not registry_path.is_file():
        return {}
    try:
        data = json.loads(registry_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_registry(registry_path: Path, data: dict[str, dict[str, Any]]) -> None:
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = registry_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(registry_path)


def register_authorized_links(
    registry_path: Path,
    links: list[StreamLink],
    filename_fn: Callable[[StreamLink], str],
    item_id: str | None = None,
) -> list[str]:
    """Store authorized download URLs keyed by their hash token and return tokens."""
    registry = _read_registry(registry_path)
    now_ts = time.time()
    now_iso = datetime.now(timezone.utc).isoformat()
    tokens: list[str] = []

    for link in links:
        token = compute_url_token(link.url)
        registry[token] = {
            "token": token,
            "url": link.url,
            "slug_filename": filename_fn(link),
            "content_type": link.content_type.value,
            "item_id": item_id or link.id,
            "season_num": link.season_num,
            "episode_num": link.episode_num,
            "created_at": now_iso,
            "created_ts": now_ts,
        }
        tokens.append(token)

    _write_registry(registry_path, registry)
    return tokens


def resolve_authorized_link(
    registry_path: Path,
    token: str,
    ttl_seconds: float = DEFAULT_LINK_TTL_SECONDS,
) -> dict[str, Any]:
    """Look up an authorized download token and enforce its TTL."""
    registry = _read_registry(registry_path)
    entry = registry.get(token)
    if not isinstance(entry, dict) or not entry.get("url"):
        raise NotFoundError(f"Unknown or unauthorized download token: {token!r}")

    created_ts = float(entry.get("created_ts", 0.0))
    if (time.time() - created_ts) > ttl_seconds:
        raise ValueError(f"Download token has expired (older than {int(ttl_seconds)}s): {token!r}")

    return entry
