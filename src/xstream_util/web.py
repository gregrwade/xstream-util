"""Server-rendered Flask web UI for navigating type -> categories -> lists -> items."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .downloader import format_bytes, format_speed
from .library import _parent_show_slug, get_bookmark
from .models import ContentType
from .provider import NotFoundError, ProviderError
from .service import (
    XstreamService,
    build_download_filename,
    canonical_slug,
    configure_logging,
    render_wget_script,
)

_BASE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{{ title }} - xstream-util</title>
  <style>
    body { font-family: system-ui, sans-serif; max-width: 960px; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; color: #1f2937; }
    header { border-bottom: 1px solid #e5e7eb; padding-bottom: 0.75rem; margin-bottom: 1.5rem; display: flex; justify-content: space-between; align-items: baseline; }
    nav.breadcrumbs { font-size: 0.9rem; color: #4b5563; margin-bottom: 1rem; }
    nav.breadcrumbs a { color: #2563eb; text-decoration: none; }
    form.search { margin: 1rem 0; display: flex; gap: 0.5rem; }
    input[type="text"] { padding: 0.4rem 0.6rem; flex: 1; max-width: 360px; }
    button, .btn { padding: 0.4rem 0.8rem; background: #2563eb; color: #fff; border: none; border-radius: 4px; text-decoration: none; cursor: pointer; display: inline-block; font-size: 0.9rem; }
    ul.tree { list-style: none; padding: 0; }
    ul.tree li { padding: 0.45rem 0.6rem; border-bottom: 1px solid #f3f4f6; display: flex; justify-content: space-between; align-items: center; gap: 1rem; }
    ul.tree li a:not(.btn) { color: #1d4ed8; text-decoration: none; font-weight: 500; }
    .meta { color: #6b7280; font-size: 0.85rem; }
    .card { background: #f9fafb; border: 1px solid #e5e7eb; border-radius: 6px; padding: 1rem; margin: 1rem 0; }
    .downloaded { background: #ecfdf5; border-left: 4px solid #10b981; }
    .failed-row { background: #fef2f2; border-left: 4px solid #ef4444; }
    .badge { display: inline-block; padding: 0.1rem 0.45rem; border-radius: 999px; font-size: 0.78rem; font-weight: 600; background: #d1fae5; color: #065f46; }
    .tabs { display: flex; flex-wrap: wrap; gap: 0.4rem; margin: 1rem 0; }
    .tabs a { padding: 0.3rem 0.65rem; border: 1px solid #d1d5db; border-radius: 4px; text-decoration: none; color: #374151; }
    .tabs a.active { background: #2563eb; color: #fff; border-color: #2563eb; }
    code { background: #f3f4f6; padding: 0.15rem 0.35rem; border-radius: 3px; word-break: break-all; }
  </style>
</head>
<body>
  <header>
    <strong><a href="/" style="color:inherit;text-decoration:none;">xstream-util</a></strong>
    <span class="meta">
      <a href="/" style="color:#2563eb;text-decoration:none;margin-right:1rem;">Media Library</a>
      <a href="/iptv" style="color:#2563eb;text-decoration:none;margin-right:1rem;">Browse IPTV</a>
      <a href="/downloads" style="color:#2563eb;text-decoration:none;margin-right:1rem;">Downloads</a>
      provider: {{ provider_name }}
    </span>
  </header>
  {% if breadcrumbs %}
  <nav class="breadcrumbs">
    {% for label, href in breadcrumbs %}
      {% if href %}<a href="{{ href }}">{{ label }}</a> / {% else %}<span>{{ label }}</span>{% endif %}
    {% endfor %}
  </nav>
  {% endif %}
  {{ body | safe }}
</body>
</html>
"""


def _render_page(
    render_template_string: Any,
    title: str,
    provider_name: str,
    breadcrumbs: list[tuple[str, str | None]],
    body_template: str,
    **context: Any,
) -> str:
    body = render_template_string(body_template, **context)
    return render_template_string(
        _BASE_TEMPLATE,
        title=title,
        provider_name=provider_name,
        breadcrumbs=breadcrumbs,
        body=body,
    )


def create_app(service: XstreamService | None = None) -> Any:
    """Create and configure the Flask WSGI application."""
    try:
        from flask import Flask, Response, jsonify, redirect, render_template_string, request
    except ImportError as exc:
        raise RuntimeError(
            "Flask is required for the web UI. Install with: pip install -e '.[web]'"
        ) from exc

    configure_logging()
    os.environ.setdefault("XSTREAM_WORKER_STDERR", "1")
    svc = service or XstreamService.from_config()
    app = Flask(__name__)

    @app.errorhandler(NotFoundError)
    def handle_not_found(exc: NotFoundError) -> tuple[str, int]:
        html = _render_page(
            render_template_string,
            title="Not Found",
            provider_name=svc.provider_name,
            breadcrumbs=[("Home", "/"), ("Not Found", None)],
            body_template="<h1>Not Found</h1><p>{{ error }}</p>",
            error=str(exc),
        )
        return html, 404

    @app.errorhandler(ProviderError)
    @app.errorhandler(ValueError)
    def handle_provider_error(exc: Exception) -> tuple[str, int]:
        html = _render_page(
            render_template_string,
            title="Error",
            provider_name=svc.provider_name,
            breadcrumbs=[("Home", "/"), ("Error", None)],
            body_template="<h1>Error</h1><p>{{ error }}</p>",
            error=str(exc),
        )
        return html, 400

    @app.get("/")
    def index() -> str:
        items = svc.list_library()
        tv_shows = [item for item in items if item.get("content_type") == ContentType.SERIES.value]
        movies = [item for item in items if item.get("content_type") == ContentType.VOD.value]
        other_items = [
            item
            for item in items
            if item.get("content_type") not in (ContentType.SERIES.value, ContentType.VOD.value)
        ]
        orphans = [
            {
                **o,
                "size_human": format_bytes(o.get("size")),
            }
            for o in svc.list_orphaned_media()
        ]
        body = """
        <h1>Media Library</h1>
        <p class="meta">Bookmarked movies and series (matched by canonical slug across IPTV services).</p>
        {% if not items %}
        <div class="card">
          <p>Your Media Library is empty.</p>
          <p><a class="btn" href="/iptv">Browse IPTV</a> to bookmark shows and movies.</p>
        </div>
        {% else %}
        <h2>TV Shows ({{ tv_shows | length }})</h2>
        <ul class="tree">
          {% if not tv_shows %}
          <li><span class="meta">No TV shows in your library.</span></li>
          {% endif %}
          {% for item in tv_shows %}
          <li>
            <span>
              <a href="/library/{{ item.slug }}">{{ item.name }}</a>
              <span class="meta">(slug: <code>{{ item.slug }}</code>)</span>
            </span>
            <span class="meta">
              {% if item.local_count %}<span class="badge">{{ item.local_count }} downloaded</span>{% else %}0 downloaded{% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>

        <h2>Movies ({{ movies | length }})</h2>
        <ul class="tree">
          {% if not movies %}
          <li><span class="meta">No movies in your library.</span></li>
          {% endif %}
          {% for item in movies %}
          <li>
            <span>
              <a href="/library/{{ item.slug }}">{{ item.name }}</a>
              <span class="meta">(slug: <code>{{ item.slug }}</code>)</span>
            </span>
            <span class="meta">
              {% if item.local_count %}<span class="badge">{{ item.local_count }} downloaded</span>{% else %}0 downloaded{% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>

        {% if other_items %}
        <h2>Other ({{ other_items | length }})</h2>
        <ul class="tree">
          {% for item in other_items %}
          <li>
            <span>
              <a href="/library/{{ item.slug }}">{{ item.name }}</a>
              <span class="meta">({{ item.content_type }} &middot; slug: <code>{{ item.slug }}</code>)</span>
            </span>
            <span class="meta">
              {% if item.local_count %}<span class="badge">{{ item.local_count }} downloaded</span>{% else %}0 downloaded{% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>
        {% endif %}
        {% endif %}

        <h2>Orphaned Files ({{ orphans | length }})</h2>
        <p class="meta">Downloaded files not currently linked to a bookmarked library entry.</p>
        <ul class="tree">
          {% if not orphans %}
          <li><span class="meta">No orphaned files.</span></li>
          {% endif %}
          {% for o in orphans %}
          <li>
            <span>
              <code>{{ o.filename }}</code>
              <span class="meta">({{ o.content_type }} &middot; {{ o.size_human }})</span>
            </span>
            <span style="display:flex;gap:0.4rem;align-items:center;">
              <form method="post" action="/media/{{ o.slug }}/bookmark" style="margin:0;">
                <button type="submit">Add to Library</button>
              </form>
              <form method="post" action="/media/{{ o.slug }}/delete" style="margin:0;">
                <input type="hidden" name="next" value="/">
                <button type="submit" style="background:#dc2626;">Delete File</button>
              </form>
            </span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title="Media Library",
            provider_name=svc.provider_name,
            breadcrumbs=[("Media Library", None)],
            body_template=body,
            items=items,
            tv_shows=tv_shows,
            movies=movies,
            other_items=other_items,
            orphans=orphans,
        )

    @app.get("/iptv")
    def browse_iptv() -> str:
        body = """
        <h1>Browse IPTV</h1>
        <p class="meta">Select a content type to browse categories and shows.</p>
        <ul class="tree">
          {% for ct in content_types %}
          <li>
            <a href="/browse/{{ ct.value }}">{{ ct.value | upper }}</a>
            <span class="meta">Browse {{ ct.value }} categories</span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title="Browse IPTV",
            provider_name=svc.provider_name,
            breadcrumbs=[("Media Library", "/"), ("Browse IPTV", None)],
            body_template=body,
            content_types=list(ContentType),
        )

    @app.post("/library/bookmark")
    def web_bookmark_item() -> Any:
        raw_type = (request.form.get("content_type") or "").strip()
        item_id = (request.form.get("item_id") or "").strip()
        if not raw_type or not item_id:
            raise ValueError("Missing content_type or item_id")
        entry = svc.bookmark_item(ContentType(raw_type), item_id)
        return redirect(f"/library/{entry['slug']}", code=303)

    @app.post("/library/<slug>/remove")
    def web_remove_bookmark(slug: str) -> Any:
        svc.remove_bookmark(slug)
        return redirect("/", code=303)

    @app.post("/media/<item_slug>/delete")
    def web_delete_media(item_slug: str) -> Any:
        svc.delete_media(item_slug)
        next_url = (request.form.get("next") or "/").strip()
        if not next_url.startswith("/"):
            next_url = "/"
        return redirect(next_url, code=303)

    @app.post("/media/<item_slug>/bookmark")
    def web_bookmark_orphan(item_slug: str) -> Any:
        entry = svc.bookmark_orphan(item_slug)
        return redirect(f"/library/{entry['slug']}", code=303)

    @app.get("/library/<slug>")
    def library_detail(slug: str) -> str:
        bookmark = get_bookmark(svc.library_dir, slug)
        if bookmark.get("content_type") == ContentType.VOD.value:
            refresh = request.args.get("refresh") == "1"
            data = svc.get_library_vod(slug, refresh=refresh)
            body = """
            <h1>{{ bookmark.name }}</h1>
            <div class="card">
              <div><strong>Slug:</strong> <code>{{ bookmark.slug }}</code> &middot; <strong>Type:</strong> vod
              {% if data.downloaded %} &middot; <span class="badge">Downloaded</span>{% endif %}</div>
              {% if bookmark.genre %}<div><strong>Genre:</strong> {{ bookmark.genre }}</div>{% endif %}
              {% if bookmark.release_date %}<div><strong>Released:</strong> {{ bookmark.release_date }}</div>{% endif %}
              {% if bookmark.plot %}<p>{{ bookmark.plot }}</p>{% endif %}
              <div style="display:flex;gap:0.5rem;align-items:center;margin-top:0.5rem;">
                <form method="post" action="/library/{{ bookmark.slug }}/remove" style="margin:0;">
                  <button type="submit">Remove from Library</button>
                </form>
                {% if not data.downloaded %}
                <a class="btn" style="background:#6b7280;" href="/library/{{ bookmark.slug }}?refresh=1">Refresh Sources</a>
                {% endif %}
              </div>
            </div>
            {% if data.local %}
            <div class="downloaded" style="padding:0.6rem;display:flex;justify-content:space-between;align-items:center;">
              <span>Local file: <code>{{ data.local.filename }}</code></span>
              <form method="post" action="/media/{{ bookmark.slug }}/delete" style="margin:0;">
                <input type="hidden" name="next" value="/library/{{ bookmark.slug }}">
                <button type="submit" style="background:#dc2626;">Delete File</button>
              </form>
            </div>
            {% endif %}
            {% if not data.downloaded %}
            <h2>IPTV Sources ({{ data.sources | length }})</h2>
            <ul class="tree">
              {% if not data.sources %}
              <li><span class="meta">No matching VOD streams found on active IPTV provider.</span></li>
              {% endif %}
              {% for src in data.sources %}
              <li>
                <span>[{{ src.service }}] {{ src.name }} &middot; <code>{{ src.slug_filename }}</code></span>
                <form method="post" action="/downloads/start" style="margin:0;">
                  <input type="hidden" name="token" value="{{ src.token }}">
                  <button type="submit">Download</button>
                </form>
              </li>
              {% endfor %}
            </ul>
            {% endif %}
            """
            return _render_page(
                render_template_string,
                title=bookmark.get("name", slug),
                provider_name=svc.provider_name,
                breadcrumbs=[("Media Library", "/"), (bookmark.get("name", slug), None)],
                body_template=body,
                bookmark=bookmark,
                data=data,
            )

        raw_season = request.args.get("season")
        season_num = int(raw_season) if raw_season and raw_season.isdigit() else None
        refresh = request.args.get("refresh") == "1"
        data = svc.get_library_series(slug, season=season_num, refresh=refresh)
        body = """
        <h1>{{ bookmark.name }}</h1>
        <div class="card">
          <div><strong>Slug:</strong> <code>{{ bookmark.slug }}</code> &middot; <strong>Type:</strong> series</div>
          {% if bookmark.genre %}<div><strong>Genre:</strong> {{ bookmark.genre }}</div>{% endif %}
          {% if bookmark.release_date %}<div><strong>Released:</strong> {{ bookmark.release_date }}</div>{% endif %}
          {% if bookmark.plot %}<p>{{ bookmark.plot }}</p>{% endif %}
          <div style="display:flex;gap:0.5rem;align-items:center;margin-top:0.5rem;">
            <form method="post" action="/library/{{ bookmark.slug }}/remove" style="margin:0;">
              <button type="submit">Remove from Library</button>
            </form>
            <a class="btn" style="background:#6b7280;" href="/library/{{ bookmark.slug }}?{% if data.selected_season is not none %}season={{ data.selected_season }}&amp;{% endif %}refresh=1">Refresh Episodes</a>
          </div>
        </div>
        {% if data.seasons %}
        <div class="tabs">
          {% for s in data.seasons %}
          <a href="/library/{{ bookmark.slug }}?season={{ s }}" class="{% if s == data.selected_season %}active{% endif %}">Season {{ s }}</a>
          {% endfor %}
        </div>
        {% endif %}
        <h2>Season {{ data.selected_season if data.selected_season is not none else '?' }} ({{ data.episodes | length }} episodes)</h2>
        <ul class="tree">
          {% if not data.episodes %}
          <li><span class="meta">No episodes found for this season.</span></li>
          {% endif %}
          {% for ep in data.episodes %}
          <li class="{% if ep.downloaded %}downloaded{% endif %}" style="flex-direction:column;align-items:flex-start;gap:0.4rem;">
            <div>
              <strong>S{{ '%02d' % ep.season_num }}E{{ '%02d' % ep.episode_num }}</strong> {{ ep.title }}
              {% if ep.downloaded %}<span class="badge">Downloaded: {{ ep.local.filename }}</span>{% endif %}
            </div>
            <div style="display:flex;gap:0.4rem;align-items:center;flex-wrap:wrap;">
              {% if ep.downloaded %}
                <form method="post" action="/media/{{ ep.episode_slug }}/delete" style="margin:0;">
                  <input type="hidden" name="next" value="/library/{{ bookmark.slug }}?season={{ data.selected_season }}">
                  <button type="submit" style="background:#dc2626;">Delete File</button>
                </form>
              {% elif ep.sources %}
                {% for src in ep.sources %}
                <form method="post" action="/downloads/start" style="margin:0;">
                  <input type="hidden" name="token" value="{{ src.token }}">
                  <button type="submit" title="{{ src.service }}: {{ src.show_name }} ({{ src.slug_filename }})">
                    {% if ep.sources | length > 1 %}Download ({{ src.show_name }}){% else %}Download{% endif %}
                  </button>
                </form>
                {% endfor %}
              {% else %}
                <span class="meta">Unavailable on active IPTV</span>
              {% endif %}
            </div>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title=bookmark.get("name", slug),
            provider_name=svc.provider_name,
            breadcrumbs=[("Media Library", "/"), (bookmark.get("name", slug), None)],
            body_template=body,
            bookmark=bookmark,
            data=data,
        )

    @app.get("/browse/<content_type>")
    def browse_categories(content_type: str) -> str:
        ct = ContentType(content_type)
        search = request.args.get("search", "").strip() or None
        categories = svc.get_categories(ct, search=search)
        body = """
        <h1>{{ ct.value | upper }} Categories</h1>
        <form class="search" method="get" action="/browse/{{ ct.value }}">
          <input type="text" name="search" value="{{ search or '' }}" placeholder="Filter categories...">
          <button type="submit">Filter</button>
          {% if search %}<a class="btn" href="/browse/{{ ct.value }}">Clear</a>{% endif %}
        </form>
        <ul class="tree">
          {% for cat in categories %}
          <li>
            <a href="/browse/{{ ct.value }}/{{ cat.id }}">{{ cat.name }}</a>
            <span class="meta">ID: {{ cat.id }}</span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title=f"{ct.value.upper()} Categories",
            provider_name=svc.provider_name,
            breadcrumbs=[("Home", "/"), (ct.value.upper(), None)],
            body_template=body,
            ct=ct,
            categories=categories,
            search=search,
        )

    @app.get("/browse/<content_type>/<category_id>")
    def browse_items(content_type: str, category_id: str) -> str:
        ct = ContentType(content_type)
        search = request.args.get("search", "").strip() or None
        items = svc.list_shows(ct, category_id=category_id, search=search)
        try:
            category_names = {c.id: c.name for c in svc.get_categories(ct)}
        except ProviderError:
            category_names = {}
        category_label = category_names.get(category_id, category_id)
        body = """
        <h1>{{ ct.value | upper }} Shows ({{ category_label }})</h1>
        <form class="search" method="get" action="/browse/{{ ct.value }}/{{ category_id }}">
          <input type="text" name="search" value="{{ search or '' }}" placeholder="Search titles...">
          <button type="submit">Search</button>
          {% if search %}<a class="btn" href="/browse/{{ ct.value }}/{{ category_id }}">Clear</a>{% endif %}
        </form>
        <p class="meta">{{ items | length }} item(s)</p>
        <ul class="tree">
          {% for item in items %}
          <li>
            <a href="/item/{{ ct.value }}/{{ item.id }}">{{ item.name }}</a>
            <span class="meta">
              ID: {{ item.id }}
              {% if item.container_extension %} [{{ item.container_extension }}]{% endif %}
              {% if item.category_id %} &middot; {{ category_names.get(item.category_id, 'cat:' + item.category_id) }}{% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title=f"{ct.value.upper()} - {category_label}",
            provider_name=svc.provider_name,
            breadcrumbs=[
                ("Home", "/"),
                (ct.value.upper(), f"/browse/{ct.value}"),
                (category_label, None),
            ],
            body_template=body,
            ct=ct,
            category_id=category_id,
            category_label=category_label,
            category_names=category_names,
            items=items,
            search=search,
        )

    @app.get("/item/<content_type>/<item_id>")
    def item_detail(content_type: str, item_id: str) -> str:
        ct = ContentType(content_type)
        meta = svc.get_metadata(ct, item_id)
        links = svc.get_stream_links(ct, item_id)
        tokens = svc.authorize_links(links, item_id=item_id)
        show_slug = canonical_slug(meta.name or item_id)
        bookmarked = svc.is_bookmarked(show_slug)
        link_rows = [
            (link, build_download_filename(link), tok)
            for link, tok in zip(links, tokens)
        ]
        body = """
        <h1>{{ meta.name or ('Item ' + meta.id) }}</h1>
        <div class="card">
          <div><strong>ID:</strong> {{ meta.id }} &middot; <strong>Type:</strong> {{ ct.value }} &middot; <strong>Slug:</strong> <code>{{ show_slug }}</code></div>
          {% if meta.genre %}<div><strong>Genre:</strong> {{ meta.genre }}</div>{% endif %}
          {% if meta.release_date %}<div><strong>Released:</strong> {{ meta.release_date }}</div>{% endif %}
          {% if meta.rating %}<div><strong>Rating:</strong> {{ meta.rating }}</div>{% endif %}
          {% if meta.duration %}<div><strong>Duration:</strong> {{ meta.duration }}</div>{% endif %}
          {% if meta.plot %}<p>{{ meta.plot }}</p>{% endif %}
          <p style="display:flex;gap:0.5rem;align-items:center;flex-wrap:wrap;">
            {% if ct.value in ('vod', 'series') %}
              {% if bookmarked %}
              <a class="btn" href="/library/{{ show_slug }}">View in Media Library</a>
              {% else %}
              <form method="post" action="/library/bookmark" style="margin:0;">
                <input type="hidden" name="content_type" value="{{ ct.value }}">
                <input type="hidden" name="item_id" value="{{ meta.id }}">
                <button type="submit">Add to Media Library</button>
              </form>
              {% endif %}
            {% endif %}
            <a class="btn" href="/item/{{ ct.value }}/{{ meta.id }}/download.sh">Download wget script</a>
          </p>
        </div>
        <h2>Stream / Download Links ({{ links | length }})</h2>
        <ul class="tree">
          {% for link, link_slug, link_token in link_rows %}
          <li>
            <span>{{ link.title }} &middot; <code>{{ link_slug }}</code></span>
            <span style="display:flex;align-items:center;gap:0.5rem;">
              <code>{{ link_token }}</code>
              <form method="post" action="/downloads/start" style="margin:0;">
                <input type="hidden" name="token" value="{{ link_token }}">
                <button type="submit">Download</button>
              </form>
            </span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title=meta.name or item_id,
            provider_name=svc.provider_name,
            breadcrumbs=[
                ("Home", "/"),
                (ct.value.upper(), f"/browse/{ct.value}"),
                (meta.name or item_id, None),
            ],
            body_template=body,
            ct=ct,
            meta=meta,
            links=links,
            show_slug=show_slug,
            bookmarked=bookmarked,
            link_rows=link_rows,
        )

    @app.get("/item/<content_type>/<item_id>/download.sh")
    def item_download_script(content_type: str, item_id: str) -> Response:
        ct = ContentType(content_type)
        links = svc.get_stream_links(ct, item_id)
        script = render_wget_script(links, user_agent=svc.config.user_agent)
        return Response(script, mimetype="text/x-shellscript")

    @app.get("/downloads")
    def downloads_page() -> str:
        jobs = svc.list_downloads()
        job_rows = []
        for job in jobs:
            total = job.get("total_size")
            done_bytes = int(job.get("resumed_from") or 0) + int(job.get("bytes_written") or 0)
            if job.get("status") == "completed":
                pct_str = "100%"
            elif total and int(total) > 0:
                pct_str = f"{min(100, int((done_bytes / int(total)) * 100))}%"
            else:
                pct_str = "?%"
            item_slug = Path(str(job.get("slug_filename") or "")).stem
            show_slug, _ = _parent_show_slug(item_slug) if item_slug else ("", None)
            in_library = bool(show_slug and svc.is_bookmarked(show_slug))
            job_rows.append(
                {
                    **job,
                    "item_slug": item_slug,
                    "show_slug": show_slug,
                    "in_library": in_library,
                    "written_human": format_bytes(done_bytes),
                    "total_human": format_bytes(total),
                    "speed_human": format_speed(job.get("speed_bps")),
                    "percent_human": pct_str,
                }
            )
        main_jobs = [j for j in job_rows if j.get("status") not in ("cancelled", "failed")]
        stopped_jobs = [j for j in job_rows if j.get("status") in ("cancelled", "failed")]
        body = """
        <h1>Downloads</h1>
        <p class="meta"><a class="btn" href="/downloads">Refresh</a></p>
        <ul class="tree">
          {% if not main_jobs %}
          <li><span class="meta">No active or completed downloads.</span></li>
          {% endif %}
          {% for job in main_jobs %}
          <li>
            <div style="min-width:0;">
              <div><strong>{{ job.slug_filename }}</strong></div>
              <div class="meta">
                {{ job.status }} &middot; {{ job.percent_human }} &middot; {{ job.written_human }}{% if job.total_size %} / {{ job.total_human }}{% endif %} &middot; {{ job.speed_human }} &middot; token: <code>{{ job.token }}</code>
              </div>
            </div>
            <span style="display:flex;gap:0.4rem;align-items:center;flex-wrap:nowrap;flex-shrink:0;white-space:nowrap;">
              {% if job.status in ('queued', 'downloading') %}
              <form method="post" action="/downloads/{{ job.token }}/cancel" style="margin:0;">
                <button type="submit">Cancel</button>
              </form>
              {% elif job.status == 'completed' and job.item_slug %}
                {% if job.in_library %}
                <a class="btn" href="/library/{{ job.show_slug }}">In Library</a>
                {% else %}
                <form method="post" action="/media/{{ job.item_slug }}/bookmark" style="margin:0;">
                  <button type="submit">Add to Library</button>
                </form>
                {% endif %}
                <form method="post" action="/downloads/{{ job.token }}/dismiss" style="margin:0;">
                  <button type="submit" style="background:#6b7280;" title="Remove from Downloads list without deleting the file">Dismiss</button>
                </form>
                <form method="post" action="/downloads/{{ job.token }}/delete" style="margin:0;">
                  <button type="submit" style="background:#dc2626;">Delete File</button>
                </form>
              {% endif %}
            </span>
          </li>
          {% endfor %}
        </ul>

        <h2>Cancelled &amp; Failed ({{ stopped_jobs | length }})</h2>
        <ul class="tree">
          {% if not stopped_jobs %}
          <li><span class="meta">No cancelled or failed downloads.</span></li>
          {% endif %}
          {% for job in stopped_jobs %}
          <li class="failed-row">
            <div style="min-width:0;">
              <div><strong>{{ job.slug_filename }}</strong></div>
              <div class="meta">
                {{ job.status }} &middot; {{ job.percent_human }} &middot; {{ job.written_human }}{% if job.total_size %} / {{ job.total_human }}{% endif %} &middot; token: <code>{{ job.token }}</code>{% if job.error %} &middot; {{ job.error }}{% endif %}
              </div>
            </div>
            <span style="display:flex;gap:0.4rem;align-items:center;flex-wrap:nowrap;flex-shrink:0;white-space:nowrap;">
              <form method="post" action="/downloads/{{ job.token }}/resume" style="margin:0;">
                <button type="submit">Resume</button>
              </form>
              <form method="post" action="/downloads/{{ job.token }}/delete" style="margin:0;">
                <button type="submit" style="background:#dc2626;">Delete</button>
              </form>
            </span>
          </li>
          {% endfor %}
        </ul>
        """
        return _render_page(
            render_template_string,
            title="Downloads",
            provider_name=svc.provider_name,
            breadcrumbs=[("Home", "/"), ("Downloads", None)],
            body_template=body,
            main_jobs=main_jobs,
            stopped_jobs=stopped_jobs,
        )

    @app.post("/downloads/start")
    def web_start_download() -> Any:
        token = (request.form.get("token") or "").strip()
        if not token:
            raise ValueError("Missing required 'token'")
        svc.start_download(token)
        return redirect("/downloads", code=303)

    @app.post("/downloads/<token>/cancel")
    def web_cancel_download(token: str) -> Any:
        svc.cancel_download(token)
        return redirect("/downloads", code=303)

    @app.post("/downloads/<token>/resume")
    def web_resume_download(token: str) -> Any:
        svc.resume_download(token)
        return redirect("/downloads", code=303)

    @app.post("/downloads/<token>/delete")
    def web_delete_download(token: str) -> Any:
        svc.delete_download_and_file(token)
        return redirect("/downloads", code=303)

    @app.post("/downloads/<token>/dismiss")
    def web_dismiss_download(token: str) -> Any:
        svc.dismiss_download(token)
        return redirect("/downloads", code=303)

    @app.post("/api/v1/downloads")
    def api_start_download() -> tuple[Any, int]:
        payload = request.get_json(silent=True) or {}
        token = str(payload.get("token") or "").strip()
        if not token:
            return jsonify({"error": "Missing required 'token' field"}), 400
        output = payload.get("output")
        job = svc.start_download(token, output=output)
        return jsonify(job), 202

    @app.get("/api/v1/downloads")
    def api_list_downloads() -> Any:
        status = request.args.get("status")
        return jsonify(svc.list_downloads(status=status))

    @app.get("/api/v1/downloads/<token>")
    def api_get_download(token: str) -> Any:
        return jsonify(svc.get_download(token))

    @app.post("/api/v1/downloads/<token>/cancel")
    @app.delete("/api/v1/downloads/<token>")
    def api_cancel_download(token: str) -> Any:
        return jsonify(svc.cancel_download(token))

    return app
