# `xstream-util`

A zero-dependency Python 3.10+ console CLI utility for querying Xtream Codes IPTV APIs for show listings, metadata, and stream download links, built around a pluggable `StreamProvider` interface.

## Features
- **Zero third-party dependencies**: Uses only the Python standard library.
- **Pluggable provider architecture**: `XtreamClient` implements `StreamProvider`; alternate backends can be registered via `register_provider(name, factory)` and selected with `--provider`.
- **Layered configuration**: Resolves settings in order `CLI flags > Environment variables > config.json`.

## Running Locally

Run directly without installing:

```bash
PYTHONPATH=src python3 -m xstream_util --help
```

Or install locally in editable mode:

```bash
pip install -e .
xstream --help
```

To enable the server-rendered Flask web UI (requires Flask, e.g. `pip install flask` or `sudo apt install python3-flask`):

```bash
PYTHONPATH=src python3 -m xstream_util serve --host 127.0.0.1 --port 5000
```

## Configuration

By default, the CLI looks for `./config.toml` in the current directory, then `~/.config/xstream-util/config.toml`, or a custom path via `--config PATH`. Multiple IPTV services are configured under `[profiles.*]` (selected via `default_profile`, `XTREAM_PROFILE`, or `--profile NAME`), and `downloads_dir` sets the root directory for downloaded media (default `./downloads`).

Environment variables:
- `XTREAM_PROFILE`
- `XTREAM_URL`
- `XTREAM_USER`
- `XTREAM_PASS`
- `XTREAM_USER_AGENT`
- `XTREAM_PROVIDER`
- `XTREAM_TIMEOUT`
- `XTREAM_DOWNLOADS_DIR`

## CLI Examples

```bash
# Verify account credentials
PYTHONPATH=src python3 -m xstream_util info-account

# List VOD categories
PYTHONPATH=src python3 -m xstream_util categories --type vod

# Search series
PYTHONPATH=src python3 -m xstream_util list --type series --search "expanse"

# Inspect metadata (and episodes for series)
PYTHONPATH=src python3 -m xstream_util metadata --type series --id 301

# Get stream/download links (default format: URLs)
PYTHONPATH=src python3 -m xstream_util links --type series --id 301 --season 1 --episode 1

# Generate a wget download script using links --format script
PYTHONPATH=src python3 -m xstream_util links --type series --id 301 --format script > download.sh

# Download and cache categories and show list for a given type
PYTHONPATH=src python3 -m xstream_util cache --type series

# Query strictly from local JSON cache files (zero network calls)
PYTHONPATH=src python3 -m xstream_util --provider cache list --type series --search "expanse"

# Search categories and pipe the matched ID into list (fails if 0 or >1 match)
PYTHONPATH=src python3 -m xstream_util categories --type series --search "REALITY SHOWS" --id-only \
  | PYTHONPATH=src python3 -m xstream_util list --type series --category-id -

# Default 'auto' provider: uses local cache if younger than --max-age (default 3600s), else fetches & caches
PYTHONPATH=src python3 -m xstream_util --max-age 1800 list --type series --search "expanse"

# Show all languages (override default non-EN skip-languages filter)
PYTHONPATH=src python3 -m xstream_util --all-languages list --type series --search "expanse"

# Start an async (resumable) download and get a tracking token
PYTHONPATH=src python3 -m xstream_util download "http://example.com/series/u/p/30101.mp4" -o the_expanse_s01e01

# List all downloads or poll by token, and cancel by token
PYTHONPATH=src python3 -m xstream_util downloads
PYTHONPATH=src python3 -m xstream_util downloads --token <TOKEN>
PYTHONPATH=src python3 -m xstream_util download-cancel <TOKEN>

# Virtual Media Library (bookmark, list, inspect by season)
PYTHONPATH=src python3 -m xstream_util bookmark --type series --id 44545
PYTHONPATH=src python3 -m xstream_util library
PYTHONPATH=src python3 -m xstream_util library-show the_expanse --season 1
```

## Local JSON Cache Output

`categories`, `list`, and `metadata` automatically save pretty-printed normalized JSON files into `./.cache/` (override with `--cache-dir PATH`):
- `categories_<type>.json`
- `list_<type>[_cat_<id>][_search_<query>].json`
- `metadata_<type>_<id>.json`

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
