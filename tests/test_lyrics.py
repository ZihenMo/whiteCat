"""Tests for NetEase + LRCLIB synced lyrics matching (title, artist, and duration version scoring)."""

from __future__ import annotations

import httpx
import pytest

from app.media.lyrics import fetch_best_lyrics, parse_lrc, score_lyric_candidate


def test_parse_lrc_and_duration_artist_version_scoring():
    lrc = "[00:00.000] 作词 : 黄家驹\n[00:18.466]今天我 寒夜里看雪飘过\n[00:25.110]怀着冷却了的心窝漂远方\n"
    parsed = parse_lrc(lrc)
    assert len(parsed) == 3
    assert parsed[1]["time_sec"] == pytest.approx(18.466)
    assert parsed[1]["text"] == "今天我 寒夜里看雪飘过"

    # Studio version matching duration (~274s) must outrank Live version (~350s)
    studio_score = score_lyric_candidate(
        "冰雨",
        ["刘德华"],
        275.0,
        query_title="刘德华 冰雨",
        target_duration_sec=274.0,
    )
    live_score = score_lyric_candidate(
        "冰雨(Live)",
        ["刘德华"],
        350.7,
        query_title="刘德华 冰雨",
        target_duration_sec=274.0,
    )
    assert studio_score > live_score + 4.0

    # Different song by the same artist must be rejected even if duration is close
    wrong_song_score = score_lyric_candidate(
        "一起走过的日子",
        ["刘德华"],
        274.0,
        query_title="刘德华 冰雨",
        target_duration_sec=274.0,
    )
    assert wrong_song_score < 0.0


@pytest.mark.asyncio
async def test_fetch_best_lyrics_picks_duration_matched_netease_version():
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "music.163.com/api/search/get" in url:
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "result": {
                        "songs": [
                            {
                                "id": 110397,
                                "name": "冰雨(Live)",
                                "artists": [{"name": "刘德华"}],
                                "duration": 350700,
                            },
                            {
                                "id": 109888,
                                "name": "冰雨",
                                "artists": [{"name": "刘德华"}],
                                "duration": 274500,
                            },
                        ]
                    },
                },
            )
        if "music.163.com/api/song/lyric" in url:
            assert "id=109888" in url
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "lrc": {"lyric": "[00:17.483]我是在等待一个女孩\n[00:23.633]还是在等待沉沦苦海\n"},
                },
            )
        raise AssertionError(f"unexpected URL: {url}")

    res = await fetch_best_lyrics(
        "刘德华 冰雨",
        duration_sec=274.0,
        transport=httpx.MockTransport(handler),
    )
    assert res is not None
    assert res["source"] == "netease"
    assert res["matched_title"] == "冰雨"
    assert res["matched_artist"] == "刘德华"
    assert res["duration_diff_sec"] == 0.5
    assert "我是在等待一个女孩" in res["lyrics"]
