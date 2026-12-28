"""Verify toddler phonetic fuzzy matching and spontaneous poem utterance detection."""

from __future__ import annotations

from app.media.pinyin_utils import match_toddler_utterance, match_track_by_query

SAMPLE_TRACKS = [
    {
        "id": 1,
        "title": "咏鹅",
        "category": "poem",
        "lyrics_text": "鹅，鹅，鹅，曲项向天歌。白毛浮绿水，红掌拨清波。",
        "is_blacklisted": False,
    },
    {
        "id": 2,
        "title": "静夜思",
        "category": "poem",
        "lyrics_text": "床前明月光，疑是地上霜。举头望明月，低头思故乡。",
        "is_blacklisted": False,
    },
    {
        "id": 3,
        "title": "画",
        "category": "poem",
        "lyrics_text": "远看山有色，近听水无声。春去花还在，人来鸟不惊。",
        "is_blacklisted": False,
    },
    {
        "id": 4,
        "title": "风",
        "category": "poem",
        "lyrics_text": "解落三秋叶，能开二月花。过江千尺浪，入竹万竿斜。",
        "is_blacklisted": False,
    },
    {
        "id": 5,
        "title": "小燕子",
        "category": "song",
        "lyrics_text": "小燕子，穿花衣，年年春天来这里。",
        "is_blacklisted": False,
    },
    {
        "id": 6,
        "title": "坏掉的缓存",
        "category": "song",
        "lyrics_text": "",
        "is_blacklisted": True,
    },
]


def test_lyric_opening_matches_poem_for_toddler_utterance():
    """Prevents regression where toddler reciting '鹅鹅鹅' fails to resolve to 《咏鹅》."""
    res = match_toddler_utterance("鹅鹅鹅", SAMPLE_TRACKS)
    assert res is not None
    assert res.track["title"] == "咏鹅"


def test_stuttering_toddler_utterance_still_matches():
    """Prevents regression where repeated toddler syllables break lyric matching."""
    res = match_toddler_utterance("鹅鹅鹅鹅鹅", SAMPLE_TRACKS)
    assert res is not None
    assert res.track["title"] == "咏鹅"


def test_homophone_and_fuzzy_consonant_title_matching():
    """Prevents regression where indistinct child pronunciation ('小眼纸'/'小燕纸') misses local songs."""
    res = match_track_by_query("小燕纸", SAMPLE_TRACKS)
    assert res is not None
    assert res.track["title"] == "小燕子"

    res_poem = match_track_by_query("床前明月观", SAMPLE_TRACKS)
    assert res_poem is not None
    assert res_poem.track["title"] == "静夜思"


def test_casual_chatter_with_single_char_poem_title_does_not_false_trigger():
    """Prevents regression where casual words containing '画' or '风' falsely record a poem utterance."""
    assert match_toddler_utterance("妈妈我要喝水", SAMPLE_TRACKS) is None
    assert match_toddler_utterance("画", SAMPLE_TRACKS) is None
    assert match_toddler_utterance("风", SAMPLE_TRACKS) is None
    assert match_toddler_utterance("外面风好大", SAMPLE_TRACKS) is None


def test_blacklisted_track_is_excluded_from_matches():
    """Prevents regression where blacklisted cache entries are returned for playback."""
    assert match_track_by_query("坏掉的缓存", SAMPLE_TRACKS) is None
