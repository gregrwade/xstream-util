"""Shared application service layer and common logging for CLI and web UI."""

from __future__ import annotations

import logging
import re
import shlex
from pathlib import Path
from typing import Any

from . import auto_cache as _auto_cache  # noqa: F401
from . import local_cache as _local_cache  # noqa: F401
from . import xtream as _xtream  # noqa: F401
from .auto_cache import AutoCacheProvider
from .cache import (
    DEFAULT_CACHE_DIR,
    cache_filename_categories,
    cache_filename_list,
    cache_filename_metadata,
    write_cache_json,
)
from .config import ConnectionConfig, load_config
from .downloader import (
    DownloadResult,
    cancel_download_job,
    download_file,
    get_download_job,
    list_download_jobs,
    resolve_download_path,
    start_async_download,
)
from .link_registry import register_authorized_links, resolve_authorized_link
from .models import Category, ContentType, ShowItem, ShowMetadata, StreamLink
from .provider import ProviderError, StreamProvider, get_provider

logger = logging.getLogger("xstream_util")


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure common logging format for CLI and web controllers."""
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        logger.addHandler(handler)
    logger.setLevel(level)
    return logger


class XstreamService:
    """Unified execution layer shared by the CLI and Flask web controller."""

    def __init__(
        self,
        config: ConnectionConfig,
        cache_dir: str | Path = DEFAULT_CACHE_DIR,
        provider: StreamProvider | None = None,
    ) -> None:
        self.config = config
        base_cache_dir = Path(cache_dir)
        self.cache_dir = (
            base_cache_dir / config.profile if config.profile else base_cache_dir
        )
        self.downloads_state_dir = base_cache_dir / "downloads"
        self.link_registry_path = base_cache_dir / "authorized_links.json"
        self.provider_name = config.provider.strip().lower()
        self.provider = provider or get_provider(
            config.provider,
            url=config.url or "",
            username=config.username or "",
            password=config.password or "",
            user_agent=config.user_agent,
            timeout=config.timeout,
            cache_dir=self.cache_dir,
            max_age=config.max_age,
        )
        self._should_write_cache = self.provider_name not in ("cache", "auto")
        self._skip_pattern = _compile_skip_pattern(config.skip_languages)

    def _is_skipped_text(self, text: str | None) -> bool:
        return bool(text and self._skip_pattern and self._skip_pattern.search(text))

    def _raw_category_names(self, content_type: ContentType) -> dict[str, str]:
        try:
            return {c.id: c.name for c in self.provider.get_categories(content_type)}
        except ProviderError:
            return {}

    @classmethod
    def from_config(
        cls,
        config_path: str | Path | None = None,
        cli_overrides: dict[str, Any] | None = None,
        cache_dir: str | Path = DEFAULT_CACHE_DIR,
    ) -> XstreamService:
        cfg = load_config(config_path=config_path, cli_overrides=cli_overrides)
        return cls(config=cfg, cache_dir=cache_dir)

    def authenticate(self) -> dict[str, Any]:
        logger.info("[%s] authenticate", self.provider_name)
        return self.provider.authenticate()

    def get_categories(
        self,
        content_type: ContentType,
        search: str | None = None,
    ) -> list[Category]:
        categories = self.provider.get_categories(content_type)
        if self._should_write_cache:
            write_cache_json(
                self.cache_dir,
                cache_filename_categories(content_type),
                [c.to_dict() for c in categories],
            )
        if not any(c.id.lower() == "all" for c in categories):
            categories = [
                Category(id="all", name="ALL", content_type=content_type),
                *categories,
            ]
        if self._skip_pattern:
            categories = [
                c for c in categories
                if c.id.lower() == "all" or not self._is_skipped_text(c.name)
            ]
        if search:
            q = search.lower()
            categories = [c for c in categories if q in c.name.lower()]
        logger.info(
            "[%s] get_categories type=%s search=%r -> %d",
            self.provider_name,
            content_type.value,
            search,
            len(categories),
        )
        return categories

    def list_shows(
        self,
        content_type: ContentType,
        category_id: str | None = None,
        search: str | None = None,
    ) -> list[ShowItem]:
        effective_category_id = (
            None if (category_id and category_id.lower() == "all") else category_id
        )
        items = self.provider.list_shows(
            content_type,
            category_id=effective_category_id,
            search=search,
        )
        if self._should_write_cache:
            write_cache_json(
                self.cache_dir,
                cache_filename_list(
                    content_type,
                    category_id=effective_category_id,
                    search=search,
                ),
                [i.to_dict() for i in items],
            )
        if self._skip_pattern:
            cat_names = self._raw_category_names(content_type)
            items = [
                i for i in items
                if not self._is_skipped_text(i.name)
                and not self._is_skipped_text(cat_names.get(i.category_id or ""))
            ]
        logger.info(
            "[%s] list_shows type=%s category_id=%r search=%r -> %d",
            self.provider_name,
            content_type.value,
            category_id,
            search,
            len(items),
        )
        return items

    def get_metadata(self, content_type: ContentType, item_id: str) -> ShowMetadata:
        meta = self.provider.get_metadata(content_type, item_id)
        if self._should_write_cache:
            write_cache_json(
                self.cache_dir,
                cache_filename_metadata(content_type, item_id),
                meta.to_dict(),
            )
        logger.info(
            "[%s] get_metadata type=%s id=%s -> %r",
            self.provider_name,
            content_type.value,
            item_id,
            meta.name,
        )
        return meta

    def get_stream_links(
        self,
        content_type: ContentType,
        item_id: str,
        season: int | None = None,
        episode: int | None = None,
        ext: str | None = None,
    ) -> list[StreamLink]:
        links = self.provider.get_stream_links(
            content_type,
            item_id,
            season=season,
            episode=episode,
            ext=ext,
        )
        logger.info(
            "[%s] get_stream_links type=%s id=%s season=%r episode=%r -> %d",
            self.provider_name,
            content_type.value,
            item_id,
            season,
            episode,
            len(links),
        )
        return links

    def sync_cache(
        self,
        content_type: ContentType,
        category_id: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        source = (
            self.provider.remote
            if isinstance(self.provider, AutoCacheProvider)
            else self.provider
        )
        categories = source.get_categories(content_type)
        write_cache_json(
            self.cache_dir,
            cache_filename_categories(content_type),
            [c.to_dict() for c in categories],
        )
        items = source.list_shows(
            content_type,
            category_id=category_id,
            search=search,
        )
        write_cache_json(
            self.cache_dir,
            cache_filename_list(
                content_type,
                category_id=category_id,
                search=search,
            ),
            [i.to_dict() for i in items],
        )
        logger.info(
            "[%s] sync_cache type=%s categories=%d items=%d cache_dir=%s",
            self.provider_name,
            content_type.value,
            len(categories),
            len(items),
            self.cache_dir,
        )
        return {
            "type": content_type.value,
            "cache_dir": str(self.cache_dir),
            "categories": len(categories),
            "items": len(items),
        }

    def authorize_links(self, links: list[StreamLink]) -> list[str]:
        return register_authorized_links(
            self.link_registry_path,
            links,
            filename_fn=build_download_filename,
        )

    def start_download(
        self,
        token: str,
        output: str | None = None,
    ) -> dict[str, Any]:
        entry = resolve_authorized_link(self.link_registry_path, token)
        stream_url = str(entry["url"])
        target_output = output or entry.get("slug_filename")
        dest_path = resolve_download_path(
            self.config.downloads_dir,
            target_output,
            fallback_url=stream_url,
        )
        job = start_async_download(
            state_dir=self.downloads_state_dir,
            url=stream_url,
            dest_path=dest_path,
            user_agent=self.config.user_agent,
            timeout=self.config.timeout,
        )
        logger.info(
            "[%s] start_download link_token=%s job_token=%s path=%s pid=%s",
            self.provider_name,
            token,
            job["token"],
            job["path"],
            job["pid"],
        )
        return job

    def list_downloads(self, status: str | None = None) -> list[dict[str, Any]]:
        jobs = list_download_jobs(self.downloads_state_dir)
        if status:
            target = status.strip().lower()
            jobs = [j for j in jobs if str(j.get("status", "")).lower() == target]
        logger.info(
            "[%s] list_downloads status=%r -> %d",
            self.provider_name,
            status,
            len(jobs),
        )
        return jobs

    def get_download(self, token: str) -> dict[str, Any]:
        job = get_download_job(self.downloads_state_dir, token)
        logger.info(
            "[%s] get_download token=%s status=%s",
            self.provider_name,
            token,
            job.get("status"),
        )
        return job

    def cancel_download(self, token: str) -> dict[str, Any]:
        job = cancel_download_job(self.downloads_state_dir, token)
        logger.info(
            "[%s] cancel_download token=%s status=%s",
            self.provider_name,
            token,
            job.get("status"),
        )
        return job

    def download_stream(
        self,
        stream_url: str,
        output: str | None = None,
    ) -> DownloadResult:
        dest_path = resolve_download_path(
            self.config.downloads_dir,
            output,
            fallback_url=stream_url,
        )
        result = download_file(
            url=stream_url,
            dest_path=dest_path,
            user_agent=self.config.user_agent,
            timeout=self.config.timeout,
        )
        logger.info(
            "[%s] download_stream path=%s bytes_written=%d total_size=%d resumed=%s",
            self.provider_name,
            result.path,
            result.bytes_written,
            result.total_size,
            result.resumed,
        )
        return result


def _compile_skip_pattern(skip_languages: tuple[str, ...]) -> re.Pattern[str] | None:
    """Compile a regex matching IPTV language prefixes/tags like 'FR -', '|FR|', '[FR]'."""
    codes = [re.escape(code.strip()) for code in skip_languages if code.strip()]
    if not codes:
        return None
    joined = "|".join(codes)
    return re.compile(rf"(?:^|[|\[(])\s*(?:{joined})\s*(?:[-:|\]\)]|$)", re.IGNORECASE)


_LEADING_TAG_RE = re.compile(
    r"^(?:[|\[(][A-Za-z0-9+_-]{1,8}[|\])]\s*|[A-Za-z0-9+]{1,6}\s*[-:|]\s*)"
)
_YEAR_TAG_RE = re.compile(r"[\(\[]\s*(?:19|20)\d{2}\s*[\)\]]")
_REGION_TAG_RE = re.compile(r"[\(\[]\s*[A-Z]{2,3}\s*[\)\]]")
_QUALITY_TOKEN_RE = re.compile(
    r"\b(?:4k|uhd|fhd|hd|sd|2160p|1080p|720p|hdr|hevc|x264|x265)\b",
    re.IGNORECASE,
)


def _sanitize_name(name: str) -> str:
    """Convert a show or stream title into lowercase underscore-separated words."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "stream"


def canonical_slug(name: str) -> str:
    """Normalize a show/movie title into a durable canonical slug (stripping source/quality/year)."""
    cleaned = name.strip()
    while True:
        updated = _LEADING_TAG_RE.sub("", cleaned, count=1).strip()
        if updated == cleaned:
            break
        cleaned = updated
    cleaned = _YEAR_TAG_RE.sub(" ", cleaned)
    cleaned = _REGION_TAG_RE.sub(" ", cleaned)
    cleaned = _QUALITY_TOKEN_RE.sub(" ", cleaned)
    return _sanitize_name(cleaned)


def build_link_slug(link: StreamLink) -> str:
    """Build format-independent canonical slug like the_expanse_s01e01."""
    base = canonical_slug(link.show_name or link.title or link.id)
    if link.season_num is not None and link.episode_num is not None:
        return f"{base}_s{link.season_num:02d}e{link.episode_num:02d}"
    return base


def build_download_filename(link: StreamLink) -> str:
    """Build canonical slug filename like the_expanse_s01e01.mkv from a StreamLink."""
    slug = build_link_slug(link)
    ext = (link.container_extension or "mp4").lstrip(".")
    return f"{slug}.{ext}"


def render_wget_script(
    links: list[StreamLink],
    user_agent: str | None = None,
) -> str:
    """Render a POSIX sh script using wget to download all given StreamLinks."""
    lines = ["#!/bin/sh", "set -eu", ""]
    ua_flag = f"--user-agent={shlex.quote(user_agent)} " if user_agent else ""
    for link in links:
        filename = build_download_filename(link)
        lines.append(
            f"wget -c {ua_flag}-O {shlex.quote(filename)} {shlex.quote(link.url)}"
        )
    return "\n".join(lines) + "\n"
