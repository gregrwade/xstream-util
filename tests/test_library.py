"""Tests for Virtual Media Library, TVMaze caching/fallback, and season grouping."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xstream_util.cli import main  # noqa: E402
from xstream_util.config import ConnectionConfig  # noqa: E402
from xstream_util.models import ContentType  # noqa: E402
from xstream_util.service import XstreamService  # noqa: E402
from xstream_util.tvmaze import fetch_show_episodes  # noqa: E402
from tests.mock_server import MockXtreamServer  # noqa: E402


class TestVirtualMediaLibrary(unittest.TestCase):
    def test_bookmark_list_remove_and_season_grouping_with_local_highlight(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)

            # Pre-seed TVMaze cache for the_expanse (including S01E03 not on mock IPTV)
            tvmaze_dir = cache_dir / "tvmaze"
            tvmaze_dir.mkdir(parents=True, exist_ok=True)
            (tvmaze_dir / "the_expanse.json").write_text(
                json.dumps(
                    {
                        "name": "The Expanse",
                        "_embedded": {
                            "episodes": [
                                {"id": 1, "season": 1, "number": 1, "name": "Dulcinea", "runtime": 47},
                                {"id": 2, "season": 1, "number": 2, "name": "The Big Empty", "runtime": 44},
                                {"id": 3, "season": 1, "number": 3, "name": "Remember the Cant", "runtime": 43},
                                {"id": 4, "season": 2, "number": 1, "name": "Safe", "runtime": 45},
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )

            # Pre-seed a locally downloaded episode (S01E01)
            (dl_dir / "the_expanse_s01e01.mp4").write_bytes(b"video-bytes")

            with MockXtreamServer() as server:
                cfg = ConnectionConfig(
                    provider="auto",
                    url=server.url,
                    username="testuser",
                    password="testpass",
                    downloads_dir=str(dl_dir),
                )
                svc = XstreamService(config=cfg, cache_dir=cache_dir)

                # Initially empty
                self.assertEqual(svc.list_library(), [])

                # Bookmark series 301 ("The Expanse")
                bm = svc.bookmark_item(ContentType.SERIES, "301")
                self.assertEqual(bm["slug"], "the_expanse")
                self.assertTrue((cache_dir / "library" / "the_expanse.json").is_file())

                lib = svc.list_library()
                self.assertEqual(len(lib), 1)
                self.assertEqual(lib[0]["local_count"], 1)

                # Inspect Season 1: 3 episodes (1 local + 2 IPTV available, 1 missing from IPTV)
                s1 = svc.get_library_series("the_expanse", season=1)
                self.assertEqual(s1["seasons"], [1, 2])
                self.assertEqual(s1["selected_season"], 1)
                self.assertEqual(len(s1["episodes"]), 3)

                ep1, ep2, ep3 = s1["episodes"]
                self.assertTrue(ep1["downloaded"])
                self.assertEqual(len(ep1["sources"]), 1)
                self.assertFalse(ep2["downloaded"])
                self.assertEqual(len(ep2["sources"]), 1)
                self.assertFalse(ep3["downloaded"])
                self.assertEqual(ep3["sources"], [])

                # Remove bookmark
                self.assertTrue(svc.remove_bookmark("the_expanse"))
                self.assertEqual(svc.list_library(), [])

    def test_cli_library_bookmark_and_library_show(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            with MockXtreamServer() as server:
                base_args = [
                    "--url",
                    server.url,
                    "--username",
                    "testuser",
                    "--password",
                    "testpass",
                    "--cache-dir",
                    str(cache_dir),
                    "--downloads-dir",
                    str(dl_dir),
                ]
                # Empty library
                out = io.StringIO()
                err = io.StringIO()
                self.assertEqual(main([*base_args, "library"], stdout=out, stderr=err), 0)
                self.assertIn("Media Library is empty", out.getvalue())

                # Bookmark VOD 201 ("The Matrix")
                out = io.StringIO()
                self.assertEqual(
                    main([*base_args, "bookmark", "--type", "vod", "--id", "201"], stdout=out, stderr=err),
                    0,
                )
                self.assertIn("Bookmarked The Matrix as the_matrix", out.getvalue())

                # Inspect library-show
                out = io.StringIO()
                self.assertEqual(
                    main([*base_args, "library-show", "the_matrix"], stdout=out, stderr=err),
                    0,
                )
                self.assertIn("The Matrix (the_matrix) [MISSING]", out.getvalue())
                self.assertIn("the_matrix.mkv", out.getvalue())

    def test_tvmaze_offline_fallback_returns_empty_without_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch("urllib.request.urlopen", side_effect=OSError("offline")):
                eps = fetch_show_episodes("The Expanse", Path(tmp), "the_expanse")
                self.assertEqual(eps, [])

    def test_orphaned_files_rebookmark_and_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            media_dir = cache_dir / "media"
            dl_dir.mkdir(parents=True, exist_ok=True)
            media_dir.mkdir(parents=True, exist_ok=True)

            # Create an unbookmarked downloaded episode + its 1:1 media JSON
            (dl_dir / "the_expanse_s01e01.mkv").write_bytes(b"abc")
            (media_dir / "the_expanse_s01e01.json").write_text(
                json.dumps(
                    {
                        "slug_filename": "the_expanse_s01e01.mkv",
                        "path": str(dl_dir / "the_expanse_s01e01.mkv"),
                        "metadata": {"name": "The Expanse", "genre": "Sci-Fi"},
                    }
                ),
                encoding="utf-8",
            )

            svc = XstreamService(
                config=ConnectionConfig(provider="cache", downloads_dir=str(dl_dir)),
                cache_dir=cache_dir,
            )

            # 1. Shows up as orphaned
            orphans = svc.list_orphaned_media()
            self.assertEqual(len(orphans), 1)
            self.assertEqual(orphans[0]["slug"], "the_expanse_s01e01")
            self.assertEqual(orphans[0]["show_slug"], "the_expanse")
            self.assertEqual(orphans[0]["content_type"], "series")

            # 2. Re-bookmark from orphan -> no longer orphaned, now in library
            bm = svc.bookmark_orphan("the_expanse_s01e01")
            self.assertEqual(bm["slug"], "the_expanse")
            self.assertEqual(bm["name"], "The Expanse")
            self.assertEqual(svc.list_orphaned_media(), [])
            self.assertEqual(len(svc.list_library()), 1)

            # 3. Delete media removes both video file and media JSON
            self.assertTrue(svc.delete_media("the_expanse_s01e01"))
            self.assertFalse((dl_dir / "the_expanse_s01e01.mkv").exists())
            self.assertFalse((media_dir / "the_expanse_s01e01.json").exists())
            self.assertFalse(svc.delete_media("the_expanse_s01e01"))

            with self.assertRaises(ValueError):
                svc.delete_media("../bad")

    def test_bookmark_cleans_provider_tags_on_save_and_load(self) -> None:
        from xstream_util.library import bookmark_show, get_bookmark, list_bookmarks
        from xstream_util.models import ContentType, ShowMetadata

        with tempfile.TemporaryDirectory() as tmp:
            lib_dir = Path(tmp) / "library"
            entry1 = bookmark_show(
                lib_dir,
                ShowMetadata(
                    id="10",
                    name="EN - The Curse Of Oak Island (2014) (US)",
                    content_type=ContentType.SERIES,
                ),
                "the_curse_of_oak_island",
            )
            self.assertEqual(entry1["name"], "The Curse Of Oak Island")

            entry2 = bookmark_show(
                lib_dir,
                ShowMetadata(
                    id="11",
                    name="EN - Thunderbolts* 4K (2025)",
                    content_type=ContentType.VOD,
                ),
                "thunderbolts",
            )
            self.assertEqual(entry2["name"], "Thunderbolts*")

            from xstream_util.service import canonical_slug

            self.assertEqual(canonical_slug("The Mandalorian (2019-2023)"), "the_mandalorian")
            entry3 = bookmark_show(
                lib_dir,
                ShowMetadata(
                    id="12",
                    name="The Mandalorian (2019-2023)",
                    content_type=ContentType.SERIES,
                ),
                canonical_slug("The Mandalorian (2019-2023)"),
            )
            self.assertEqual(entry3["name"], "The Mandalorian")

            # Simulate an older uncleaned JSON on disk and verify get/list clean it.
            legacy_file = lib_dir / "legacy_show.json"
            legacy_file.write_text(
                json.dumps(
                    {
                        "slug": "legacy_show",
                        "name": "|EN| Legacy Show (2022) 1080p",
                        "content_type": "series",
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(get_bookmark(lib_dir, "legacy_show")["name"], "Legacy Show")
            names = [item["name"] for item in list_bookmarks(lib_dir)]
            self.assertEqual(
                names,
                ["Legacy Show", "The Curse Of Oak Island", "The Mandalorian", "Thunderbolts*"],
            )

    def test_get_library_series_caches_season_metadata_and_supports_refresh(self) -> None:
        from unittest import mock
        from xstream_util.config import ConnectionConfig
        from xstream_util.models import ContentType, ShowItem, ShowMetadata, StreamLink
        from xstream_util.service import XstreamService

        class CountingProvider:
            def __init__(self) -> None:
                self.list_calls = 0
                self.link_calls = 0

            def list_shows(self, content_type, category_id=None, search=None):
                self.list_calls += 1
                return [ShowItem(id="99", name="The Expanse", content_type=ContentType.SERIES)]

            def get_metadata(self, content_type, item_id):
                return ShowMetadata(id=item_id, name="The Expanse", content_type=ContentType.SERIES)

            def get_stream_links(self, content_type, item_id, season=None, episode=None, ext=None):
                self.link_calls += 1
                return [
                    StreamLink(
                        id="9901",
                        title="S01E01 Dulcinea",
                        url="http://example.com/1.mkv",
                        content_type=ContentType.SERIES,
                        container_extension="mkv",
                        show_name="The Expanse",
                        season_num=1,
                        episode_num=1,
                    ),
                    StreamLink(
                        id="9902",
                        title="S02E01 Safe",
                        url="http://example.com/2.mkv",
                        content_type=ContentType.SERIES,
                        container_extension="mkv",
                        show_name="The Expanse",
                        season_num=2,
                        episode_num=1,
                    ),
                ]

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            provider = CountingProvider()
            svc = XstreamService(
                config=ConnectionConfig(provider="xtream", downloads_dir=str(dl_dir)),
                cache_dir=cache_dir,
                provider=provider,
            )
            svc.bookmark_item(ContentType.SERIES, "99")

            with mock.patch("xstream_util.service.fetch_show_episodes", return_value=[]) as tv_mock:
                res1 = svc.get_library_series("the_expanse", season=1)
                self.assertEqual(res1["seasons"], [1, 2])
                self.assertEqual(len(res1["episodes"]), 1)
                self.assertEqual(provider.list_calls, 1)
                self.assertEqual(provider.link_calls, 1)
                self.assertEqual(tv_mock.call_count, 1)

                # Switching to season 2 hits the season metadata cache without remote calls
                res2 = svc.get_library_series("the_expanse", season=2)
                self.assertEqual(res2["selected_season"], 2)
                self.assertEqual(res2["episodes"][0]["title"], "S02E01 Safe")
                self.assertEqual(provider.list_calls, 1)
                self.assertEqual(provider.link_calls, 1)
                self.assertEqual(tv_mock.call_count, 1)

                # refresh=True bypasses the cache
                svc.get_library_series("the_expanse", season=2, refresh=True)
                self.assertEqual(provider.list_calls, 2)
                self.assertEqual(provider.link_calls, 2)
                self.assertEqual(tv_mock.call_count, 2)

    def test_get_library_vod_caches_sources_and_skips_remote_when_downloaded(self) -> None:
        from xstream_util.config import ConnectionConfig
        from xstream_util.models import ContentType, ShowItem, ShowMetadata, StreamLink
        from xstream_util.service import XstreamService

        class CountingVodProvider:
            def __init__(self) -> None:
                self.list_calls = 0
                self.link_calls = 0

            def list_shows(self, content_type, category_id=None, search=None):
                self.list_calls += 1
                return [ShowItem(id="55", name="Thunderbolts*", content_type=ContentType.VOD)]

            def get_metadata(self, content_type, item_id):
                return ShowMetadata(id=item_id, name="Thunderbolts*", content_type=ContentType.VOD)

            def get_stream_links(self, content_type, item_id, season=None, episode=None, ext=None):
                self.link_calls += 1
                return [
                    StreamLink(
                        id="5501",
                        title="Thunderbolts*",
                        url="http://example.com/5501.mkv",
                        content_type=ContentType.VOD,
                        container_extension="mkv",
                        show_name="Thunderbolts*",
                    )
                ]

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "cache"
            dl_dir = Path(tmp) / "downloads"
            dl_dir.mkdir(parents=True, exist_ok=True)
            provider = CountingVodProvider()
            svc = XstreamService(
                config=ConnectionConfig(provider="xtream", downloads_dir=str(dl_dir)),
                cache_dir=cache_dir,
                provider=provider,
            )
            svc.bookmark_item(ContentType.VOD, "55")

            # First call fetches & caches sources
            res1 = svc.get_library_vod("thunderbolts")
            self.assertFalse(res1["downloaded"])
            self.assertEqual(len(res1["sources"]), 1)
            self.assertEqual(provider.list_calls, 1)
            self.assertEqual(provider.link_calls, 1)

            # Second call hits VOD cache
            res2 = svc.get_library_vod("thunderbolts")
            self.assertEqual(len(res2["sources"]), 1)
            self.assertEqual(provider.list_calls, 1)
            self.assertEqual(provider.link_calls, 1)

            # Once downloaded locally, skips remote calls completely
            (dl_dir / "thunderbolts.mkv").write_bytes(b"video")
            res3 = svc.get_library_vod("thunderbolts", refresh=True)
            self.assertEqual(provider.list_calls, 2)
            res4 = svc.get_library_vod("thunderbolts")
            self.assertTrue(res4["downloaded"])
            self.assertEqual(res4["sources"], [])
            self.assertEqual(provider.list_calls, 2)


if __name__ == "__main__":
    unittest.main()
