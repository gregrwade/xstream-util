"""Zero-dependency local mock Xtream Codes HTTP server for testing."""

from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any


class MockXtreamHandler(BaseHTTPRequestHandler):
    """Handles Xtream Codes player_api.php requests in memory."""

    valid_user = "testuser"
    valid_pass = "testpass"
    last_user_agent: str | None = None

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        type(self).last_user_agent = self.headers.get("User-Agent")
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/player_api.php":
            self._send_json(404, {"error": "not found"})
            return

        params = urllib.parse.parse_qs(parsed.query)
        user = params.get("username", [""])[0]
        password = params.get("password", [""])[0]
        action = params.get("action", [None])[0]

        if user != self.valid_user or password != self.valid_pass:
            self._send_json(200, {"user_info": {"auth": 0, "status": "Disabled"}})
            return

        if action is None:
            self._send_json(
                200,
                {
                    "user_info": {"username": user, "auth": 1, "status": "Active"},
                    "server_info": {"url": "127.0.0.1", "port": str(self.server.server_port)},
                },
            )
            return

        if action == "get_live_categories":
            self._send_json(200, [{"category_id": "1", "category_name": "News", "parent_id": 0}])
        elif action == "get_vod_categories":
            self._send_json(200, [{"category_id": "10", "category_name": "Action", "parent_id": 0}])
        elif action == "get_series_categories":
            self._send_json(200, [{"category_id": "20", "category_name": "Sci-Fi", "parent_id": 0}])
        elif action == "get_live_streams":
            streams = [
                {"stream_id": 101, "name": "Local News HD", "category_id": "1", "stream_icon": ""},
                {"stream_id": 102, "name": "Sports 1", "category_id": "2", "stream_icon": ""},
            ]
            cat = params.get("category_id", [None])[0]
            if cat:
                streams = [s for s in streams if s["category_id"] == cat]
            self._send_json(200, streams)
        elif action == "get_vod_streams":
            movies = [
                {
                    "stream_id": 201,
                    "name": "The Matrix",
                    "category_id": "10",
                    "container_extension": "mkv",
                    "rating": "8.7",
                }
            ]
            self._send_json(200, movies)
        elif action == "get_series":
            series = [
                {
                    "series_id": 301,
                    "name": "The Expanse",
                    "category_id": "20",
                    "rating": "8.5",
                }
            ]
            self._send_json(200, series)
        elif action == "get_vod_info":
            vod_id = params.get("vod_id", [""])[0]
            if vod_id != "201":
                self._send_json(200, {})
                return
            self._send_json(
                200,
                {
                    "info": {
                        "plot": "A hacker learns the truth about reality.",
                        "director": "Wachowskis",
                        "genre": "Sci-Fi",
                        "releasedate": "1999-03-31",
                        "rating": "8.7",
                        "duration": "02:16:00",
                    },
                    "movie_data": {
                        "stream_id": 201,
                        "name": "The Matrix",
                        "container_extension": "mkv",
                    },
                },
            )
        elif action == "get_series_info":
            series_id = params.get("series_id", [""])[0]
            if series_id != "301":
                self._send_json(200, {})
                return
            self._send_json(
                200,
                {
                    "info": {
                        "name": "The Expanse",
                        "plot": "Humanity colonizes the solar system.",
                        "genre": "Sci-Fi",
                        "rating": "8.5",
                    },
                    "episodes": {
                        "2": [
                            {
                                "id": "30103",
                                "episode_num": 1,
                                "season": 2,
                                "title": "Safe",
                                "container_extension": "mp4",
                            }
                        ],
                        "1": [
                            {
                                "id": "30102",
                                "episode_num": 2,
                                "season": 1,
                                "title": "The Big Empty",
                                "container_extension": "mkv",
                            },
                            {
                                "id": "30101",
                                "episode_num": 1,
                                "season": 1,
                                "title": "Dulcinea",
                                "container_extension": "mp4",
                            },
                        ],
                    },
                },
            )
        else:
            self._send_json(404, {"error": f"unknown action {action}"})


class MockXtreamServer:
    """Context manager running MockXtreamHandler on an ephemeral localhost port."""

    def __init__(self) -> None:
        self._server = HTTPServer(("127.0.0.1", 0), MockXtreamHandler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def __enter__(self) -> MockXtreamServer:
        self._thread.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)
