"""Verify Bilibili child-safety candidate filtering and ffmpeg loudnorm command generation."""

from __future__ import annotations

from pathlib import Path

from app.media.fetcher import (
    build_child_search_query,
    build_loudnorm_ffmpeg_cmd,
    parse_bilibili_duration,
    score_bilibili_candidate,
)


def test_parse_bilibili_duration_formats():
    """Prevents Bilibili M:SS strings from bypassing min/max duration safety filters."""
    assert parse_bilibili_duration("1:54") == 114.0
    assert parse_bilibili_duration("192:16") == 11536.0
    assert parse_bilibili_duration("1:02:03") == 3723.0
    assert parse_bilibili_duration(90) == 90.0
    assert parse_bilibili_duration("") == 0.0


def test_child_search_query_augments_bare_title_without_duplicating():
    """Prevents overly broad Bilibili queries from returning non-child videos."""
    assert "儿歌" in build_child_search_query("小燕子")
    assert "古诗" in build_child_search_query("咏鹅", category_hint="poem")
    assert "轻音乐" in build_child_search_query("学习背景音乐", category_hint="background")
    assert build_child_search_query("贝瓦儿歌 小燕子") == "贝瓦儿歌 小燕子"


def test_bilibili_candidate_filter_blocks_unsafe_or_extreme_duration_entries():
    """Prevents鬼畜/DJ/1-hour compilations or tiny clips from being auto-cached for a toddler."""
    assert score_bilibili_candidate({"title": "小燕子鬼畜电音版", "duration": 90, "url": "https://b23.tv/1"}) is None
    assert score_bilibili_candidate({"title": "儿歌1小时大合集", "duration": 3600, "url": "https://b23.tv/2"}) is None
    assert score_bilibili_candidate({"title": "小燕子片段", "duration": 5, "url": "https://b23.tv/3"}) is None

    good = score_bilibili_candidate(
        {"title": "贝瓦儿歌 小燕子 童声版", "duration": 110, "webpage_url": "https://www.bilibili.com/video/BV1xx"},
        query="小燕子",
    )
    unrelated = score_bilibili_candidate(
        {"title": "0-3岁早教启蒙儿歌：小鸭子嘎嘎嘎宝宝儿歌", "duration": 115, "webpage_url": "https://www.bilibili.com/video/BV3xx"},
        query="小燕子",
    )
    assert good is not None and unrelated is not None
    assert good.score > unrelated.score


def test_loudnorm_ffmpeg_cmd_enforces_target_lufs_and_stereo_mp3():
    """Prevents loudness normalization regression that could startle a toddler with loud web audio."""
    cmd = build_loudnorm_ffmpeg_cmd(
        "ffmpeg",
        Path("/tmp/raw.m4a"),
        Path("/tmp/out.mp3"),
        target_lufs=-16.0,
    )
    assert "-af" in cmd
    af_value = cmd[cmd.index("-af") + 1]
    assert "loudnorm=I=-16.0" in af_value
    assert cmd[cmd.index("-ar") + 1] == "44100"
    assert cmd[cmd.index("-ac") + 1] == "2"
