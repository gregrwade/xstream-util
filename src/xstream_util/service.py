"""Shared application service layer and common logging for CLI and web UI."""

from __future__ import annotations

import json
import logging
import re
import shlex
import time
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
    delete_download_job,
    dismiss_download_job,
    download_file,
    get_download_job,
    list_download_jobs,
    resolve_download_path,
    resume_download_job,
    start_async_download,
)
from .library import (
    bookmark_from_orphan,
    bookmark_show,
    clean_display_title,
    delete_local_media,
    find_local_media,
    find_orphaned_media,
    get_bookmark,
    list_bookmarks,
    remove_bookmark as delete_bookmark,
)
from .link_registry import register_authorized_links, resolve_authorized_link
from .models import Category, ContentType, Episode, ShowItem, ShowMetadata, StreamLink
from .provider import ProviderError, StreamProvider, get_provider
from .tvmaze import fetch_show_episodes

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
        self.media_dir = base_cache_dir / "media"
        self.library_dir = base_cache_dir / "library"
        self.library_seasons_dir = self.cache_dir / "library_seasons"
        self.library_vod_dir = self.cache_dir / "library_vod"
        self.tvmaze_dir = base_cache_dir / "tvmaze"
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

    def authorize_links(
        self,
        links: list[StreamLink],
        item_id: str | None = None,
    ) -> list[str]:
        return register_authorized_links(
            self.link_registry_path,
            links,
            filename_fn=build_download_filename,
            item_id=item_id,
        )

    def _fetch_download_metadata(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        raw_type = entry.get("content_type")
        raw_id = entry.get("item_id")
        if not raw_type or not raw_id:
            return None
        try:
            ct = ContentType(raw_type)
            meta = self.get_metadata(ct, str(raw_id))
        except (ProviderError, ValueError):
            return None

        meta_dict = meta.to_dict()
        season_num = entry.get("season_num")
        episode_num = entry.get("episode_num")
        if ct == ContentType.SERIES and season_num is not None and episode_num is not None:
            matched_ep = next(
                (
                    ep
                    for ep in meta_dict.get("episodes", [])
                    if ep.get("season_num") == season_num and ep.get("episode_num") == episode_num
                ),
                None,
            )
            meta_dict.pop("episodes", None)
            if matched_ep is not None:
                meta_dict["episode"] = matched_ep
        return meta_dict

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
        metadata = self._fetch_download_metadata(entry)
        job = start_async_download(
            state_dir=self.downloads_state_dir,
            url=stream_url,
            dest_path=dest_path,
            user_agent=self.config.user_agent,
            timeout=self.config.timeout,
            metadata=metadata,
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

    def resume_download(self, token: str) -> dict[str, Any]:
        job = resume_download_job(self.downloads_state_dir, token)
        logger.info(
            "[%s] resume_download old_token=%s new_token=%s path=%s",
            self.provider_name,
            token,
            job["token"],
            job["path"],
        )
        return job

    def delete_download_and_file(self, token: str) -> bool:
        job = get_download_job(self.downloads_state_dir, token)
        item_slug = Path(str(job.get("slug_filename") or "")).stem
        deleted_job = delete_download_job(self.downloads_state_dir, token)
        deleted_media = False
        if item_slug:
            deleted_media = delete_local_media(
                self.media_dir,
                Path(self.config.downloads_dir),
                item_slug,
            )
        logger.info(
            "[%s] delete_download_and_file token=%s slug=%s deleted_job=%s deleted_media=%s",
            self.provider_name,
            token,
            item_slug,
            deleted_job,
            deleted_media,
        )
        return deleted_job or deleted_media

    def dismiss_download(self, token: str) -> bool:
        dismissed = dismiss_download_job(self.downloads_state_dir, token)
        logger.info("[%s] dismiss_download token=%s dismissed=%s", self.provider_name, token, dismissed)
        return dismissed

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

    # --- Virtual Media Library ---

    def bookmark_item(self, content_type: ContentType, item_id: str) -> dict[str, Any]:
        meta = self.get_metadata(content_type, item_id)
        slug = canonical_slug(meta.name or item_id)
        entry = bookmark_show(self.library_dir, meta, slug)
        logger.info(
            "[%s] bookmark_item type=%s id=%s slug=%s",
            self.provider_name,
            content_type.value,
            item_id,
            slug,
        )
        return entry

    def remove_bookmark(self, slug: str) -> bool:
        removed = delete_bookmark(self.library_dir, slug)
        for cache_subdir in (self.library_seasons_dir, self.library_vod_dir):
            cache_file = cache_subdir / f"{slug}.json"
            if cache_file.is_file():
                cache_file.unlink()
        logger.info("[%s] remove_bookmark slug=%s removed=%s", self.provider_name, slug, removed)
        return removed

    def is_bookmarked(self, slug: str) -> bool:
        return (self.library_dir / f"{slug}.json").is_file()

    def list_library(self) -> list[dict[str, Any]]:
        bookmarks = list_bookmarks(self.library_dir)
        local = find_local_media(self.media_dir, Path(self.config.downloads_dir))
        for entry in bookmarks:
            slug = str(entry["slug"])
            if entry.get("content_type") == ContentType.VOD.value:
                entry["local_count"] = 1 if slug in local else 0
            else:
                prefix = f"{slug}_s"
                entry["local_count"] = sum(1 for k in local if k.startswith(prefix))
        logger.info("[%s] list_library -> %d", self.provider_name, len(bookmarks))
        return bookmarks

    def list_orphaned_media(self) -> list[dict[str, Any]]:
        orphans = find_orphaned_media(
            self.library_dir,
            self.media_dir,
            Path(self.config.downloads_dir),
        )
        logger.info("[%s] list_orphaned_media -> %d", self.provider_name, len(orphans))
        return orphans

    def delete_media(self, item_slug: str) -> bool:
        deleted = delete_local_media(
            self.media_dir,
            Path(self.config.downloads_dir),
            item_slug,
        )
        logger.info("[%s] delete_media slug=%s deleted=%s", self.provider_name, item_slug, deleted)
        return deleted

    def bookmark_orphan(self, item_slug: str) -> dict[str, Any]:
        entry = bookmark_from_orphan(
            self.library_dir,
            self.media_dir,
            Path(self.config.downloads_dir),
            item_slug,
        )
        logger.info(
            "[%s] bookmark_orphan item_slug=%s show_slug=%s",
            self.provider_name,
            item_slug,
            entry["slug"],
        )
        return entry

    def _load_cached_library_series(
        self,
        slug: str,
        max_age: float,
    ) -> tuple[
        dict[tuple[int, int], dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
    ] | None:
        cache_file = self.library_seasons_dir / f"{slug}.json"
        if not cache_file.is_file():
            return None
        if max_age >= 0 and (time.time() - cache_file.stat().st_mtime) > max_age:
            return None
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        raw_eps = data.get("episodes")
        raw_matches = data.get("iptv_matches")
        raw_links = data.get("iptv_links")
        if not isinstance(raw_eps, list) or not isinstance(raw_matches, list) or not isinstance(raw_links, list):
            return None
        ep_map: dict[tuple[int, int], dict[str, Any]] = {}
        for ep in raw_eps:
            if isinstance(ep, dict) and ep.get("season_num") is not None and ep.get("episode_num") is not None:
                key = (int(ep["season_num"]), int(ep["episode_num"]))
                ep_map[key] = ep
        return ep_map, raw_matches, raw_links

    def _save_cached_library_series(
        self,
        slug: str,
        ep_map: dict[tuple[int, int], dict[str, Any]],
        iptv_matches: list[dict[str, Any]],
        iptv_links: list[dict[str, Any]],
    ) -> None:
        self.library_seasons_dir.mkdir(parents=True, exist_ok=True)
        cache_file = self.library_seasons_dir / f"{slug}.json"
        payload = {
            "episodes": [ep_map[k] for k in sorted(ep_map)],
            "iptv_matches": iptv_matches,
            "iptv_links": iptv_links,
        }
        tmp = cache_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(cache_file)

    def get_library_series(
        self,
        slug: str,
        season: int | None = None,
        *,
        refresh: bool = False,
        max_age: float = 86400.0,
    ) -> dict[str, Any]:
        bookmark = get_bookmark(self.library_dir, slug)
        query = slug.replace("_", " ")
        local = find_local_media(self.media_dir, Path(self.config.downloads_dir))

        cached = None if refresh else self._load_cached_library_series(slug, max_age=max_age)
        if cached is not None:
            ep_map, iptv_matches, raw_iptv_links = cached
        else:
            # 1. Canonical episodes from TVMaze (cached)
            tvmaze_eps = fetch_show_episodes(query=query, cache_dir=self.tvmaze_dir, slug=slug)
            ep_map = {}
            for ep in tvmaze_eps:
                ep_map[(ep.season_num, ep.episode_num)] = {
                    "season_num": ep.season_num,
                    "episode_num": ep.episode_num,
                    "title": ep.title,
                    "duration": ep.duration,
                }

            # 2. Dynamic IPTV search matched by canonical slug
            iptv_matches = []
            raw_iptv_links = []
            service_label = self.config.title or self.config.profile or self.provider_name
            try:
                candidates = self.list_shows(ContentType.SERIES, search=query)
            except ProviderError:
                candidates = []

            seen_show_ids: set[str] = set()
            seen_ep_urls: dict[tuple[int, int], set[str]] = {}
            for show in candidates:
                if show.id in seen_show_ids or canonical_slug(show.name) != slug:
                    continue
                seen_show_ids.add(show.id)
                iptv_matches.append({"id": show.id, "name": show.name, "service": service_label})
                try:
                    links = self.get_stream_links(ContentType.SERIES, show.id)
                except ProviderError:
                    continue
                for lnk in links:
                    if lnk.season_num is None or lnk.episode_num is None:
                        continue
                    key = (lnk.season_num, lnk.episode_num)
                    if lnk.url in seen_ep_urls.setdefault(key, set()):
                        continue
                    seen_ep_urls[key].add(lnk.url)
                    if key not in ep_map:
                        ep_map[key] = {
                            "season_num": lnk.season_num,
                            "episode_num": lnk.episode_num,
                            "title": lnk.title,
                            "duration": None,
                        }
                    raw_iptv_links.append(
                        {
                            "service": service_label,
                            "show_id": show.id,
                            "show_name": show.name,
                            "link": lnk.to_dict(),
                        }
                    )

            self._save_cached_library_series(slug, ep_map, iptv_matches, raw_iptv_links)

        # 3. Also include any locally downloaded episodes even if TVMaze/IPTV lacked them
        ep_re = re.compile(rf"^{re.escape(slug)}_s(\d{{2}})e(\d{{2}})$")
        for media_slug in local:
            m = ep_re.match(media_slug)
            if m:
                key = (int(m.group(1)), int(m.group(2)))
                if key not in ep_map:
                    ep_map[key] = {
                        "season_num": key[0],
                        "episode_num": key[1],
                        "title": f"Episode {key[1]}",
                        "duration": None,
                    }

        all_seasons = sorted({s for s, _ in ep_map})
        selected_season = season if season in all_seasons else (all_seasons[0] if all_seasons else None)

        # Authorize links only for the selected season to avoid unnecessary disk writes
        iptv_sources: dict[tuple[int, int], list[dict[str, Any]]] = {}
        season_link_items: list[tuple[tuple[int, int], dict[str, Any], StreamLink]] = []
        links_by_show: dict[str, list[StreamLink]] = {}
        for item in raw_iptv_links:
            ld = item.get("link")
            if not isinstance(ld, dict):
                continue
            s_num = ld.get("season_num")
            e_num = ld.get("episode_num")
            if s_num is None or e_num is None:
                continue
            if selected_season is not None and int(s_num) != selected_season:
                continue
            lnk = StreamLink(
                id=str(ld.get("id", "")),
                title=str(ld.get("title", "")),
                url=str(ld.get("url", "")),
                content_type=ContentType(str(ld.get("content_type", ContentType.SERIES.value))),
                container_extension=ld.get("container_extension"),
                show_name=ld.get("show_name"),
                season_num=int(s_num),
                episode_num=int(e_num),
            )
            show_id = str(item.get("show_id", ""))
            links_by_show.setdefault(show_id, []).append(lnk)
            season_link_items.append(((int(s_num), int(e_num)), item, lnk))

        token_by_url: dict[tuple[str, str], str] = {}
        for show_id, show_links in links_by_show.items():
            tokens = self.authorize_links(show_links, item_id=show_id)
            for lnk, tok in zip(show_links, tokens):
                token_by_url[(show_id, lnk.url)] = tok

        for key, item, lnk in season_link_items:
            show_id = str(item.get("show_id", ""))
            tok = token_by_url.get((show_id, lnk.url))
            if not tok:
                continue
            iptv_sources.setdefault(key, []).append(
                {
                    "service": item.get("service"),
                    "show_id": show_id,
                    "show_name": item.get("show_name"),
                    "token": tok,
                    "slug_filename": build_download_filename(lnk),
                }
            )

        episodes_out: list[dict[str, Any]] = []
        for (s_num, e_num) in sorted(ep_map):
            if selected_season is not None and s_num != selected_season:
                continue
            ep_slug = f"{slug}_s{s_num:02d}e{e_num:02d}"
            local_info = local.get(ep_slug)
            episodes_out.append(
                {
                    **ep_map[(s_num, e_num)],
                    "episode_slug": ep_slug,
                    "downloaded": local_info is not None,
                    "local": local_info,
                    "sources": iptv_sources.get((s_num, e_num), []),
                }
            )

        logger.info(
            "[%s] get_library_series slug=%s season=%r cached=%s -> %d seasons, %d episodes shown",
            self.provider_name,
            slug,
            selected_season,
            cached is not None,
            len(all_seasons),
            len(episodes_out),
        )
        return {
            "bookmark": bookmark,
            "seasons": all_seasons,
            "selected_season": selected_season,
            "episodes": episodes_out,
            "iptv_matches": iptv_matches,
        }

    def _load_cached_library_vod(self, slug: str, max_age: float) -> list[dict[str, Any]] | None:
        cache_file = self.library_vod_dir / f"{slug}.json"
        if not cache_file.is_file():
            return None
        if max_age >= 0 and (time.time() - cache_file.stat().st_mtime) > max_age:
            return None
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("vod_links"), list):
            return None
        return data["vod_links"]

    def _save_cached_library_vod(self, slug: str, vod_links: list[dict[str, Any]]) -> None:
        self.library_vod_dir.mkdir(parents=True, exist_ok=True)
        cache_file = self.library_vod_dir / f"{slug}.json"
        tmp = cache_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"vod_links": vod_links}, indent=2) + "\n", encoding="utf-8")
        tmp.replace(cache_file)

    def get_library_vod(
        self,
        slug: str,
        *,
        refresh: bool = False,
        max_age: float = 86400.0,
    ) -> dict[str, Any]:
        bookmark = get_bookmark(self.library_dir, slug)
        query = slug.replace("_", " ")
        local = find_local_media(self.media_dir, Path(self.config.downloads_dir)).get(slug)
        service_label = self.config.title or self.config.profile or self.provider_name

        if local is not None and not refresh:
            return {
                "bookmark": bookmark,
                "downloaded": True,
                "local": local,
                "sources": [],
            }

        raw_vod_links = None if refresh else self._load_cached_library_vod(slug, max_age=max_age)
        if raw_vod_links is None:
            raw_vod_links = []
            try:
                candidates = self.list_shows(ContentType.VOD, search=query)
            except ProviderError:
                candidates = []

            for item in candidates:
                if canonical_slug(item.name) != slug:
                    continue
                try:
                    links = self.get_stream_links(ContentType.VOD, item.id)
                except ProviderError:
                    continue
                for lnk in links:
                    raw_vod_links.append(
                        {
                            "service": service_label,
                            "item_id": item.id,
                            "name": item.name,
                            "link": lnk.to_dict(),
                        }
                    )
            self._save_cached_library_vod(slug, raw_vod_links)

        sources: list[dict[str, Any]] = []
        links_by_item: dict[str, list[StreamLink]] = {}
        vod_items: list[tuple[str, dict[str, Any], StreamLink]] = []
        for entry in raw_vod_links:
            ld = entry.get("link")
            if not isinstance(ld, dict):
                continue
            item_id = str(entry.get("item_id", ""))
            lnk = StreamLink(
                id=str(ld.get("id", "")),
                title=str(ld.get("title", "")),
                url=str(ld.get("url", "")),
                content_type=ContentType(str(ld.get("content_type", ContentType.VOD.value))),
                container_extension=ld.get("container_extension"),
                show_name=ld.get("show_name"),
                season_num=ld.get("season_num"),
                episode_num=ld.get("episode_num"),
            )
            links_by_item.setdefault(item_id, []).append(lnk)
            vod_items.append((item_id, entry, lnk))

        token_by_url: dict[tuple[str, str], str] = {}
        for item_id, item_links in links_by_item.items():
            tokens = self.authorize_links(item_links, item_id=item_id)
            for lnk, tok in zip(item_links, tokens):
                token_by_url[(item_id, lnk.url)] = tok

        for item_id, entry, lnk in vod_items:
            tok = token_by_url.get((item_id, lnk.url))
            if not tok:
                continue
            sources.append(
                {
                    "service": entry.get("service"),
                    "item_id": item_id,
                    "name": entry.get("name"),
                    "token": tok,
                    "slug_filename": build_download_filename(lnk),
                }
            )

        return {
            "bookmark": bookmark,
            "downloaded": local is not None,
            "local": local,
            "sources": sources,
        }


def _compile_skip_pattern(skip_languages: tuple[str, ...]) -> re.Pattern[str] | None:
    """Compile a regex matching IPTV language prefixes/tags like 'FR -', '|FR|', '[FR]'."""
    codes = [re.escape(code.strip()) for code in skip_languages if code.strip()]
    if not codes:
        return None
    joined = "|".join(codes)
    return re.compile(rf"(?:^|[|\[(])\s*(?:{joined})\s*(?:[-:|\]\)]|$)", re.IGNORECASE)


def _sanitize_name(name: str) -> str:
    """Convert a show or stream title into lowercase underscore-separated words."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "stream"


def canonical_slug(name: str) -> str:
    """Normalize a show/movie title into a durable canonical slug (stripping source/quality/year)."""
    return _sanitize_name(clean_display_title(name))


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
