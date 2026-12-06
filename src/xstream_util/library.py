"""Local JSON-backed Virtual Media Library bookmarks and local media indexing."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import ContentType, ShowMetadata
from .provider import NotFoundError

_ITEM_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_]*$")
_EPISODE_SUFFIX_RE = re.compile(r"_s\d{2}e\d{2}$")
_LEADING_TAG_RE = re.compile(
    r"^(?:[|\[(][A-Za-z0-9+_-]{1,8}[|\])]\s*|[A-Za-z0-9+]{1,6}\s*[-:|]\s*)"
)
_YEAR_TAG_RE = re.compile(
    r"[\(\[]\s*(?:19|20)\d{2}(?:\s*[-–—]\s*(?:(?:19|20)\d{2}|present)?)?\s*[\)\]]",
    re.IGNORECASE,
)
_REGION_TAG_RE = re.compile(r"[\(\[]\s*[A-Z]{2,3}\s*[\)\]]")
_QUALITY_TOKEN_RE = re.compile(
    r"\b(?:4k|uhd|fhd|hd|sd|2160p|1080p|720p|hdr|hevc|x264|x265)\b",
    re.IGNORECASE,
)


def clean_display_title(name: str) -> str:
    """Strip IPTV language prefixes, year/region tags, and quality tokens from a title."""
    cleaned = name.strip()
    while True:
        updated = _LEADING_TAG_RE.sub("", cleaned, count=1).strip()
        if updated == cleaned:
            break
        cleaned = updated
    cleaned = _YEAR_TAG_RE.sub(" ", cleaned)
    cleaned = _REGION_TAG_RE.sub(" ", cleaned)
    cleaned = _QUALITY_TOKEN_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or name.strip()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(path)


def bookmark_show(
    library_dir: Path,
    meta: ShowMetadata,
    slug: str,
) -> dict[str, Any]:
    """Save or update a bookmarked movie/series in library_dir/<slug>.json."""
    cleaned_name = clean_display_title(meta.name) if meta.name else ""
    entry: dict[str, Any] = {
        "slug": slug,
        "name": cleaned_name or slug.replace("_", " ").title(),
        "content_type": meta.content_type.value,
        "plot": meta.plot,
        "cast": meta.cast,
        "director": meta.director,
        "genre": meta.genre,
        "release_date": meta.release_date,
        "rating": meta.rating,
        "duration": meta.duration,
        "cover_url": meta.cover_url,
        "bookmarked_at": _utc_now_iso(),
    }
    _write_json_atomic(library_dir / f"{slug}.json", entry)
    return entry


def remove_bookmark(library_dir: Path, slug: str) -> bool:
    """Remove a bookmarked show/movie by slug. Returns True if removed."""
    target = library_dir / f"{slug}.json"
    if not target.is_file():
        return False
    target.unlink()
    return True


def get_bookmark(library_dir: Path, slug: str) -> dict[str, Any]:
    """Load a single bookmark by slug or raise NotFoundError."""
    target = library_dir / f"{slug}.json"
    if not target.is_file():
        raise NotFoundError(f"Library item not found: {slug!r}")
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise NotFoundError(f"Unable to read library item {slug!r}: {exc}") from exc
    if not isinstance(data, dict):
        raise NotFoundError(f"Invalid library entry for {slug!r}")
    if data.get("name"):
        data["name"] = clean_display_title(str(data["name"])) or str(data["name"])
    return data


def list_bookmarks(library_dir: Path) -> list[dict[str, Any]]:
    """Return all bookmarked library entries sorted by name."""
    if not library_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for path in sorted(library_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("slug"):
            if data.get("name"):
                data["name"] = clean_display_title(str(data["name"])) or str(data["name"])
            entries.append(data)
    entries.sort(key=lambda e: str(e.get("name", "")).lower())
    return entries


def find_local_media(media_dir: Path, downloads_dir: Path) -> dict[str, dict[str, Any]]:
    """Index locally downloaded media files by extensionless slug."""
    local: dict[str, dict[str, Any]] = {}

    if downloads_dir.is_dir():
        for file_path in sorted(downloads_dir.iterdir()):
            if not file_path.is_file() or file_path.name.startswith("."):
                continue
            slug = file_path.stem
            local[slug] = {
                "slug": slug,
                "filename": file_path.name,
                "path": str(file_path),
                "size": file_path.stat().st_size,
            }

    if media_dir.is_dir():
        for meta_path in sorted(media_dir.glob("*.json")):
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            slug = meta_path.stem
            disk_path = Path(str(data.get("path") or ""))
            if not disk_path.is_file() and slug not in local:
                continue
            existing = local.get(slug, {})
            local[slug] = {
                "slug": slug,
                "filename": data.get("slug_filename") or existing.get("filename"),
                "path": str(disk_path) if disk_path.is_file() else existing.get("path"),
                "size": disk_path.stat().st_size if disk_path.is_file() else existing.get("size"),
                "metadata": data.get("metadata"),
            }

    return local


def delete_local_media(
    media_dir: Path,
    downloads_dir: Path,
    item_slug: str,
) -> bool:
    """Delete downloaded video file(s) and .cache/media/<item_slug>.json for a slug."""
    if not _ITEM_SLUG_RE.match(item_slug):
        raise ValueError(f"Invalid media slug: {item_slug!r}")

    deleted = False
    if downloads_dir.is_dir():
        for file_path in downloads_dir.iterdir():
            if file_path.is_file() and file_path.stem == item_slug:
                file_path.unlink()
                deleted = True

    meta_file = media_dir / f"{item_slug}.json"
    if meta_file.is_file():
        meta_file.unlink()
        deleted = True

    return deleted


def _parent_show_slug(item_slug: str) -> tuple[str, ContentType]:
    if _EPISODE_SUFFIX_RE.search(item_slug):
        return _EPISODE_SUFFIX_RE.sub("", item_slug), ContentType.SERIES
    return item_slug, ContentType.VOD


def find_orphaned_media(
    library_dir: Path,
    media_dir: Path,
    downloads_dir: Path,
) -> list[dict[str, Any]]:
    """Return downloaded media items whose show/movie is not in the Media Library."""
    bookmarked_slugs = {str(b["slug"]) for b in list_bookmarks(library_dir)}
    local = find_local_media(media_dir, downloads_dir)
    orphans: list[dict[str, Any]] = []
    for item_slug, info in local.items():
        show_slug, ct = _parent_show_slug(item_slug)
        if show_slug in bookmarked_slugs:
            continue
        orphans.append(
            {
                **info,
                "show_slug": show_slug,
                "content_type": ct.value,
            }
        )
    return orphans


def bookmark_from_orphan(
    library_dir: Path,
    media_dir: Path,
    downloads_dir: Path,
    item_slug: str,
) -> dict[str, Any]:
    """Create a library bookmark for an orphaned local media file."""
    local = find_local_media(media_dir, downloads_dir)
    info = local.get(item_slug)
    if info is None:
        raise NotFoundError(f"Orphaned media file not found: {item_slug!r}")

    show_slug, ct = _parent_show_slug(item_slug)
    embedded = info.get("metadata") if isinstance(info.get("metadata"), dict) else {}
    name = str(embedded.get("name") or show_slug.replace("_", " ").title())
    meta = ShowMetadata(
        id=str(embedded.get("id") or show_slug),
        name=name,
        content_type=ct,
        plot=embedded.get("plot"),
        cast=embedded.get("cast"),
        director=embedded.get("director"),
        genre=embedded.get("genre"),
        release_date=embedded.get("release_date"),
        rating=embedded.get("rating"),
        duration=embedded.get("duration"),
        cover_url=embedded.get("cover_url"),
    )
    return bookmark_show(library_dir, meta, show_slug)
