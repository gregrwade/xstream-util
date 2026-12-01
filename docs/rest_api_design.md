# REST API Design (`xstream-util`)

A RESTful JSON API wrapper around `XstreamService` and `StreamProvider`, sharing the exact same execution and logging layer as the CLI and server-rendered Flask UI.

## Architecture Diagram

```mermaid
flowchart LR
    CLI["CLI (cli.py)"] --> SVC["XstreamService (service.py)\n+ common logging"]
    WEB["Web UI (web.py)"] --> SVC
    REST["REST API (/api/v1/*)"] --> SVC

    SVC --> AUTO["AutoCacheProvider ('auto')"]
    AUTO -->|fresh hit| CACHE["LocalCacheProvider ('cache')"]
    AUTO -->|miss / expired| XTREAM["XtreamClient ('xtream')"]
    XTREAM --> SERVER["Xtream Server (player_api.php)"]
```

## REST Endpoints (`/api/v1`)

| HTTP Method & Path | Maps to (`XstreamService` / `StreamProvider`) | Query / Body Parameters | Response |
| :--- | :--- | :--- | :--- |
| `GET /api/v1/providers` | `list_providers()` | — | `200` JSON array of provider names |
| `GET /api/v1/account` | `authenticate()` | `?provider=` | `200` Account & server info JSON |
| `GET /api/v1/{type}/categories` | `get_categories(type, search)` | `type` (`live\|vod\|series`), `?search=` | `200` JSON array of `Category` (with `ALL` first) |
| `GET /api/v1/{type}/shows` | `list_shows(type, category_id, search)` | `?category_id=`, `?search=` | `200` JSON array of `ShowItem` |
| `GET /api/v1/{type}/shows/{id}` | `get_metadata(type, id)` | — | `200` `ShowMetadata` JSON (incl. `episodes`) |
| `GET /api/v1/{type}/shows/{id}/links` | `get_stream_links(type, id, ...)` | `?season=`, `?episode=`, `?ext=` | `200` JSON array of `StreamLink` |
| `GET /api/v1/{type}/shows/{id}/download-script` | `get_stream_links` + `render_wget_script` | `?season=`, `?episode=`, `?ext=` | `200` `text/x-shellscript` |
| `POST /api/v1/{type}/cache` | `sync_cache(type, category_id, search)` | Optional JSON `{category_id, search}` | `200` Cache sync summary JSON |

### Common Error Mapping
- `NotFoundError` → `404 Not Found` (`{"error": "..."}`)
- `AuthenticationError` → `401 Unauthorized` (`{"error": "..."}`)
- `ValueError` / `ConfigError` → `400 Bad Request` (`{"error": "..."}`)
- `ProviderError` → `502 Bad Gateway` (`{"error": "..."}`)

## Example Flow (`curl`)

1. **Find the `Sci-Fi` series category ID**:
   ```bash
   curl -s "http://127.0.0.1:5000/api/v1/series/categories?search=sci-fi"
   ```
   ```json
   [{"id": "20", "name": "Sci-Fi", "content_type": "series", "parent_id": "0"}]
   ```

2. **List series in that category**:
   ```bash
   curl -s "http://127.0.0.1:5000/api/v1/series/shows?category_id=20&search=expanse"
   ```
   ```json
   [{"id": "301", "name": "The Expanse", "content_type": "series", "category_id": "20"}]
   ```

3. **Get Season 1 Episode 1 stream link**:
   ```bash
   curl -s "http://127.0.0.1:5000/api/v1/series/shows/301/links?season=1&episode=1"
   ```
   ```json
   [
     {
       "id": "30101",
       "title": "S01E01 - Dulcinea",
       "url": "http://vpn.auratrcx.xyz/series/2e3003cbd2/a171f7ca36d9/30101.mp4",
       "content_type": "series",
       "container_extension": "mp4",
       "show_name": "The Expanse",
       "season_num": 1,
       "episode_num": 1
     }
   ]
   ```
