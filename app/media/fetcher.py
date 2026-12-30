"""Bilibili child-safe audio search, URL import, and ffmpeg loudnorm permanent local caching."""

from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.config import AppConfig
from app.db.models import Repository
from app.media.library import get_ffmpeg_exe, probe_audio_duration, sanitize_filename

logger = logging.getLogger(__name__)

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def parse_bilibili_duration(raw: Any) -> float:
    """Parse Bilibili duration strings like '1:54', '192:16', '1:02:03', or numeric seconds."""
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw or "").strip()
    if not text:
        return 0.0
    if text.isdigit():
        return float(text)
    parts = text.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return 0.0
    if len(nums) == 2:
        return nums[0] * 60.0 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]
    return 0.0

# Filter out unsuitable or noisy Bilibili videos for a ~2-year-old toddler
BLOCKED_TITLE_KEYWORDS = (
    "鬼畜",
    "恶搞",
    "鬼故事",
    "恐怖",
    "惊悚",
    "鬼片",
    "血腥",
    "整蛊",
    "dj",
    "电音",
    "蹦迪",
    "鬼",
    "沙雕",
    "毁童年",
    "1小时",
    "2小时",
    "3小时",
    "超长合集",
    "连播",
    "连放",
    "连续播",
    "串烧",
    "大合集",
    "全集",
    "合集",
    "大全",
    "100首",
    "50首",
    "30首",
)

PREFERRED_CHILD_KEYWORDS = (
    "儿歌",
    "宝宝",
    "童声",
    "古诗",
    "童谣",
    "启蒙",
    "贝瓦",
    "宝宝巴士",
    "凯叔",
    "婷婷",
    "早教",
    "朗诵",
    "摇篮曲",
    "绘本",
    "故事",
)


@dataclass(slots=True)
class CandidateMedia:
    title: str
    url: str
    duration_sec: float
    uploader: str = ""
    score: float = 0.0


def build_child_search_query(raw_query: str, category_hint: str | None = None) -> str:
    """Enhance bare queries with category-appropriate terms while keeping adult music queries clean."""
    q = raw_query.strip()
    lower = q.lower()
    if category_hint == "music":
        return q
    if category_hint == "background":
        return q if ("轻音乐" in lower or "纯音乐" in lower) else f"{q} 轻音乐 纯音乐"
    if any(k in lower for k in PREFERRED_CHILD_KEYWORDS):
        return q
    if category_hint == "poem":
        return f"{q} 古诗 儿歌 朗诵"
    if category_hint == "story":
        return f"{q} 儿童故事"
    return f"{q} 儿歌"


def score_bilibili_candidate(
    entry: dict[str, Any],
    *,
    query: str = "",
    min_duration_sec: int = 15,
    max_duration_sec: int = 900,
) -> CandidateMedia | None:
    """Validate and rank a metadata entry for child safety & relevance to query."""
    title = str(entry.get("title") or "").strip()
    if not title:
        return None
    lower_title = title.lower()
    if any(bad in lower_title for bad in BLOCKED_TITLE_KEYWORDS):
        return None

    duration = parse_bilibili_duration(entry.get("duration"))
    if duration > 0 and (duration < min_duration_sec or duration > max_duration_sec):
        return None

    url = str(entry.get("webpage_url") or entry.get("url") or "").strip()
    if not url:
        vid_id = entry.get("id")
        if vid_id:
            url = f"https://www.bilibili.com/video/{vid_id}"
        else:
            return None

    score = 1.0
    q_norm = re.sub(r"[\s《》【】（）()\-—·.,!?;:'\"~～]+", "", query.strip().lower())
    if q_norm and q_norm in re.sub(r"[\s《》【】（）()\-—·.,!?;:'\"~～]+", "", lower_title):
        score += 3.0
    for good in PREFERRED_CHILD_KEYWORDS:
        if good in lower_title:
            score += 0.35
    # Prefer studio/original versions over Live / cover / instrumental unless explicitly requested
    lower_q = query.strip().lower()
    if any(k in lower_title for k in ("live", "现场", "演唱会", "翻唱", "伴奏", "cover", "纯享")):
        if not any(k in lower_q for k in ("live", "现场", "演唱会", "翻唱", "伴奏", "cover")):
            score -= 1.4
    if any(k in lower_title for k in ("官方", "原唱", "mv", "高清", "无损", "hq")):
        score += 0.6
    # Prefer concise 30s-240s toddler tracks over 10-minute videos
    if 30 <= duration <= 240:
        score += 0.4
    elif duration > 360:
        score -= 0.2

    return CandidateMedia(
        title=title,
        url=url,
        duration_sec=duration,
        uploader=str(entry.get("uploader") or ""),
        score=score,
    )


def build_loudnorm_ffmpeg_cmd(
    ffmpeg_exe: str,
    input_path: Path,
    output_path: Path,
    *,
    target_lufs: float = -16.0,
) -> list[str]:
    """Build ffmpeg command that normalizes loudness (-16 LUFS) to protect toddler ears."""
    return [
        ffmpeg_exe,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_path),
        "-vn",
        "-af",
        f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=11",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "192k",
        str(output_path),
    ]


class BilibiliFetcher:
    """Searches Bilibili or imports URLs via yt-dlp, normalizes audio, and caches permanently."""

    def __init__(self, config: AppConfig, repo: Repository) -> None:
        self.config = config
        self.repo = repo

    async def search_and_cache(
        self,
        query: str,
        *,
        author: str = "",
        category: str = "song",
        add_to_weekly: bool = False,
        exclude_urls: set[str] | None = None,
    ) -> dict[str, Any] | None:
        """Search online for a clean match, skipping excluded URLs, download + normalize, and register in SQLite."""
        if not self.config.media.enable_bilibili_search:
            return None

        search_hint = "background" if category == "background" else category
        stored_category = "music" if category == "background" else category
        clean_author = (author or "").strip()
        clean_query = query.strip()
        search_text = (
            f"{clean_author} {clean_query}".strip()
            if clean_author and clean_author.lower() not in clean_query.lower()
            else clean_query
        )
        candidates = await self.search_candidates(search_text, category_hint=search_hint, limit=8)
        if not candidates:
            return None

        blocked = {u.strip() for u in (exclude_urls or set()) if u and u.strip()}
        chosen = next((c for c in candidates if c.url.strip() not in blocked), None)
        if chosen is None:
            return None

        return await self.import_url(
            chosen.url,
            title=clean_query or chosen.title,
            author=clean_author,
            category=stored_category,
            add_to_weekly=add_to_weekly,
        )

    async def search_candidates(
        self,
        query: str,
        *,
        category_hint: str | None = None,
        limit: int = 6,
    ) -> list[CandidateMedia]:
        search_query = build_child_search_query(query, category_hint=category_hint)
        entries = await asyncio.to_thread(self._ytdlp_search_sync, search_query, limit)
        ranked: list[CandidateMedia] = []
        for entry in entries:
            cand = score_bilibili_candidate(
                entry,
                query=query,
                min_duration_sec=self.config.media.min_duration_sec,
                max_duration_sec=self.config.media.max_duration_sec,
            )
            if cand is not None:
                ranked.append(cand)
        ranked.sort(key=lambda c: c.score, reverse=True)
        return ranked

    @staticmethod
    def _ytdlp_search_sync(search_query: str, limit: int) -> list[dict[str, Any]]:
        """Query Bilibili web search (with SPI buvid3/buvid4 priming), falling back to yt-dlp bilisearch & YouTube."""
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Origin": "https://search.bilibili.com",
            "Referer": "https://search.bilibili.com/",
        }
        try:
            with httpx.Client(follow_redirects=True, timeout=10.0, headers=headers) as client:
                # Prime buvid3/buvid4 guest fingerprint cookies to avoid Bilibili HTTP 412 anti-bot
                try:
                    spi = client.get("https://api.bilibili.com/x/frontend/finger/spi")
                    if spi.status_code == 200:
                        spi_data = (spi.json() or {}).get("data") or {}
                        if spi_data.get("b_3"):
                            client.cookies.set("buvid3", str(spi_data["b_3"]), domain=".bilibili.com")
                        if spi_data.get("b_4"):
                            client.cookies.set("buvid4", str(spi_data["b_4"]), domain=".bilibili.com")
                except Exception:
                    pass
                if not client.cookies.get("buvid3"):
                    client.get("https://www.bilibili.com/")
                resp = client.get(
                    "https://api.bilibili.com/x/web-interface/search/type",
                    params={
                        "search_type": "video",
                        "keyword": search_query,
                        "page": 1,
                        "page_size": max(limit * 2, 10),
                    },
                )
                resp.raise_for_status()
                payload = resp.json()
                items = (payload.get("data") or {}).get("result") or []
                entries: list[dict[str, Any]] = []
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    bvid = str(it.get("bvid") or "").strip()
                    if not bvid:
                        continue
                    raw_title = str(it.get("title") or "")
                    clean_title = html.unescape(_HTML_TAG_RE.sub("", raw_title)).strip()
                    entries.append(
                        {
                            "id": bvid,
                            "title": clean_title,
                            "webpage_url": f"https://www.bilibili.com/video/{bvid}",
                            "duration": parse_bilibili_duration(it.get("duration")),
                            "uploader": str(it.get("author") or ""),
                        }
                    )
                if entries:
                    return entries
        except Exception as exc:
            logger.warning("Bilibili API search failed (%s); falling back to yt-dlp", exc)

        import yt_dlp

        ydl_opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "skip_download": True,
            "socket_timeout": 10,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            try:
                info = ydl.extract_info(f"bilisearch{limit}:{search_query}", download=False)
                if info and info.get("entries"):
                    return [e for e in info["entries"] if isinstance(e, dict)]
            except Exception as exc2:
                logger.warning("yt-dlp bilisearch fallback failed (%s); falling back to YouTube", exc2)

            # Secondary fallback: YouTube search (resilient when Bilibili returns HTTP 412)
            try:
                yt_info = ydl.extract_info(f"ytsearch{limit}:{search_query}", download=False)
                yt_entries: list[dict[str, Any]] = []
                for e in (yt_info or {}).get("entries") or []:
                    if not isinstance(e, dict):
                        continue
                    vid = str(e.get("id") or "").strip()
                    url = str(e.get("webpage_url") or e.get("url") or "").strip()
                    if url and not url.startswith("http"):
                        url = f"https://www.youtube.com/watch?v={url}"
                    elif not url and vid:
                        url = f"https://www.youtube.com/watch?v={vid}"
                    if not url:
                        continue
                    yt_entries.append(
                        {
                            "id": vid,
                            "title": str(e.get("title") or "").strip(),
                            "webpage_url": url,
                            "duration": parse_bilibili_duration(e.get("duration")),
                            "uploader": str(e.get("uploader") or e.get("channel") or ""),
                        }
                    )
                if yt_entries:
                    logger.info("YouTube fallback returned %d candidates for %r", len(yt_entries), search_query)
                    return yt_entries
            except Exception as exc3:
                logger.warning("yt-dlp YouTube fallback failed: %s", exc3)
        return []

    async def import_url(
        self,
        url: str,
        *,
        title: str | None = None,
        author: str = "",
        category: str = "song",
        add_to_weekly: bool = False,
    ) -> dict[str, Any]:
        """Download any Bilibili/audio URL, normalize loudness to -16 LUFS, and persist to DB."""
        clean_url = url.strip()
        if not clean_url:
            raise ValueError("URL cannot be empty")

        existing = await self.repo.find_track_by_source_url(clean_url)
        existing_audio = self.config.resolve_data_file(existing.get("audio_path")) if existing else None
        if existing and existing_audio is not None and existing_audio.exists():
            if add_to_weekly:
                await self.repo.toggle_weekly_track(existing["id"], True)
            refreshed = await self.repo.get_track(existing["id"])
            assert refreshed is not None
            return refreshed

        self.config.ensure_directories()
        ffmpeg_exe = get_ffmpeg_exe()
        if not ffmpeg_exe:
            raise RuntimeError("ffmpeg not found; cannot normalize downloaded audio")

        downloaded_path, extracted_title = await asyncio.to_thread(self._download_raw_audio_sync, clean_url)
        try:
            final_title = (title or extracted_title or "网络音频").strip()
            url_hash = hashlib.md5(clean_url.encode("utf-8")).hexdigest()[:8]
            safe_name = sanitize_filename(final_title)[:48]
            out_path = self.config.cache_dir / f"{safe_name}_{url_hash}.mp3"

            cmd = build_loudnorm_ffmpeg_cmd(
                ffmpeg_exe,
                downloaded_path,
                out_path,
                target_lufs=self.config.media.target_lufs,
            )
            await asyncio.to_thread(self._run_ffmpeg_sync, cmd)
            duration = probe_audio_duration(out_path)
            return await self.repo.create_track(
                title=final_title,
                category=category,
                author=(author or "").strip(),
                audio_path=str(out_path.resolve()),
                duration_sec=duration,
                source_type="bilibili_cache",
                source_url=clean_url,
                add_to_weekly=add_to_weekly,
            )
        finally:
            try:
                if downloaded_path.exists():
                    downloaded_path.unlink()
            except Exception:
                pass

    @staticmethod
    def _download_raw_audio_sync(url: str) -> tuple[Path, str]:
        import yt_dlp

        tmp_dir = Path(tempfile.mkdtemp(prefix="baimao_dl_"))
        out_tmpl = str(tmp_dir / "source.%(ext)s")
        ydl_opts: dict[str, Any] = {
            "format": "bestaudio/best",
            "outtmpl": out_tmpl,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": 15,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            extracted_title = str(info.get("title") or "").strip() if isinstance(info, dict) else ""
        files = [p for p in tmp_dir.iterdir() if p.is_file()]
        if not files:
            raise RuntimeError(f"yt-dlp produced no audio file for {url}")
        return files[0], extracted_title

    @staticmethod
    def _run_ffmpeg_sync(cmd: list[str]) -> None:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg normalization failed: {proc.stderr[-300:]}")
