"""Local media library scanning, upload handling, duration probing, and fuzzy track lookup."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

from app.config import AppConfig
from app.db.models import Repository
from app.media.pinyin_utils import MatchResult, clean_text, match_toddler_utterance
from app.media.resolver import MatchOutcome, resolve_tracks

logger = logging.getLogger(__name__)

SUPPORTED_AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".aac", ".webm"}
_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_SAFE_FILENAME_RE = re.compile(r"[^\w\u4e00-\u9fff\-_. ]+")
_CACHE_HASH_SUFFIX_RE = re.compile(r"_[0-9a-fA-F]{8}$")


def strip_cache_hash_suffix(title: str) -> str:
    """Remove trailing 8-hex cache hash suffix (e.g. '小燕子_062f4bf1' -> '小燕子')."""
    return _CACHE_HASH_SUFFIX_RE.sub("", (title or "").strip()).strip()


def get_ffmpeg_exe() -> str | None:
    """Resolve ffmpeg binary: prefer system PATH, fall back to imageio-ffmpeg bundled binary."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def probe_audio_duration(file_path: Path) -> float:
    """Estimate audio file duration in seconds without requiring ffprobe."""
    if not file_path.exists():
        return 0.0
    if file_path.suffix.lower() == ".wav":
        try:
            with wave.open(str(file_path), "rb") as wf:
                frames = wf.getnframes()
                rate = wf.getframerate()
                if rate > 0:
                    return round(frames / float(rate), 2)
        except Exception:
            pass

    ffmpeg = get_ffmpeg_exe()
    if not ffmpeg:
        return 0.0
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(file_path)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        m = _DURATION_RE.search(proc.stderr or "")
        if m:
            h, mins, secs = int(m.group(1)), int(m.group(2)), float(m.group(3))
            return round(h * 3600 + mins * 60 + secs, 2)
    except Exception as exc:
        logger.debug("Duration probe failed for %s: %s", file_path, exc)
    return 0.0


def sanitize_filename(name: str) -> str:
    cleaned = _SAFE_FILENAME_RE.sub("_", name).strip(" ._")
    return cleaned or "audio_track"


class MediaLibrary:
    def __init__(self, config: AppConfig, repo: Repository) -> None:
        self.config = config
        self.repo = repo

    async def scan_local_assets(self) -> int:
        """Scan data/assets/{music,poems,cache} and register any unregistered audio files without duplicating."""
        self.config.ensure_directories()
        added = 0
        folder_map = [
            (self.config.poems_dir, "poem", "local"),
            (self.config.music_dir, "song", "local"),
            (self.config.cache_dir, "song", "bilibili_cache", False),
        ]
        all_tracks = await self.repo.list_tracks(include_blacklisted=True)
        tracks_by_clean_title = {clean_text(t["title"]): t for t in all_tracks}
        known_resolved_paths: dict[str, dict[str, Any]] = {}
        known_basenames: dict[str, dict[str, Any]] = {}
        for t in all_tracks:
            raw_ap = t.get("audio_path")
            if not raw_ap:
                continue
            resolved = self.config.resolve_data_file(raw_ap)
            if resolved is not None:
                known_resolved_paths[str(resolved.resolve())] = t
            base = Path(str(raw_ap).replace("\\", "/")).name.lower()
            if base:
                known_basenames[base] = t

        for entry in folder_map:
            folder, category, source_type = entry[:3]
            recursive = entry[3] if len(entry) > 3 else True
            if not folder.exists():
                continue
            # TTS cache subfolders (e.g. cache/tts_poems) hold generated clips, never library tracks.
            candidates = folder.rglob("*") if recursive else folder.iterdir()
            for file_path in sorted(candidates):
                if not file_path.is_file() or file_path.suffix.lower() not in SUPPORTED_AUDIO_EXTS:
                    continue
                abs_str = str(file_path.resolve())
                base_lower = file_path.name.lower()
                existing_by_path = known_resolved_paths.get(abs_str) or known_basenames.get(base_lower)
                if existing_by_path is not None:
                    if str(existing_by_path.get("audio_path") or "") != abs_str:
                        await self.repo.update_track(existing_by_path["id"], {"audio_path": abs_str})
                        existing_by_path["audio_path"] = abs_str
                    known_resolved_paths[abs_str] = existing_by_path
                    continue
                if await self.repo.find_track_by_audio_path(abs_str):
                    continue

                title = strip_cache_hash_suffix(file_path.stem) or file_path.stem.strip()
                duration = probe_audio_duration(file_path)

                existing = tracks_by_clean_title.get(clean_text(title))
                if existing:
                    if existing["category"] == "poem" and not existing.get("audio_path"):
                        await self.repo.update_track(
                            existing["id"],
                            {
                                "audio_path": abs_str,
                                "duration_sec": duration,
                                "source_type": source_type,
                            },
                        )
                        known_resolved_paths[abs_str] = existing
                        added += 1
                    continue

                created = await self.repo.create_track(
                    title=title,
                    category=category,
                    audio_path=abs_str,
                    duration_sec=duration,
                    source_type=source_type,
                )
                tracks_by_clean_title[clean_text(created["title"])] = created
                known_resolved_paths[abs_str] = created
                known_basenames[base_lower] = created
                added += 1

        return added

    async def save_uploaded_audio(
        self,
        *,
        filename: str,
        content: bytes,
        title: str | None = None,
        category: str = "song",
        add_to_weekly: bool = False,
    ) -> dict[str, Any]:
        """Persist an uploaded MP3/M4A/WAV file and register or attach it to a track."""
        self.config.ensure_directories()
        orig_path = Path(filename)
        ext = orig_path.suffix.lower()
        if ext not in SUPPORTED_AUDIO_EXTS:
            raise ValueError(f"Unsupported audio format: {ext or '(none)'}")

        display_title = (title or orig_path.stem).strip() or "未命名音频"
        target_dir = self.config.poems_dir if category == "poem" else self.config.music_dir
        safe_stem = sanitize_filename(display_title)
        target_path = target_dir / f"{safe_stem}{ext}"
        counter = 1
        while target_path.exists():
            target_path = target_dir / f"{safe_stem}_{counter}{ext}"
            counter += 1

        target_path.write_bytes(content)
        duration = probe_audio_duration(target_path)
        abs_str = str(target_path.resolve())

        # Attach audio to an existing TTS-only poem if the title matches cleanly
        if category == "poem":
            existing_poems = await self.repo.list_tracks(category="poem", include_blacklisted=True)
            for p in existing_poems:
                if clean_text(p["title"]) == clean_text(display_title):
                    updated = await self.repo.update_track(
                        p["id"],
                        {
                            "audio_path": abs_str,
                            "duration_sec": duration,
                            "source_type": "local",
                            "is_blacklisted": False,
                        },
                    )
                    if add_to_weekly and updated:
                        await self.repo.toggle_weekly_track(updated["id"], True)
                        updated = await self.repo.get_track(updated["id"])
                    assert updated is not None
                    return updated

        return await self.repo.create_track(
            title=display_title,
            category=category,
            audio_path=abs_str,
            duration_sec=duration,
            source_type="local",
            add_to_weekly=add_to_weekly,
        )

    async def resolve_track(
        self,
        query: str,
        *,
        category: str | None = None,
        author: str = "",
        intent: str = "play",
        min_score: float = 0.82,
        allow_lyrics: bool | None = None,
    ) -> MatchOutcome:
        """Resolve a spoken/typed query under strict category/author constraints (no playback side effects)."""
        tracks = await self.repo.list_tracks(include_blacklisted=False)
        return resolve_tracks(
            query,
            tracks,
            category=category,
            author=author,
            intent=intent,
            min_score=min_score,
            allow_lyrics=allow_lyrics,
        )

    async def find_best_match(
        self,
        query: str,
        *,
        category: str | None = None,
        min_score: float = 0.68,
        author: str = "",
        intent: str = "play",
    ) -> MatchResult | None:
        outcome = await self.resolve_track(
            query,
            category=category,
            author=author,
            intent=intent,
            min_score=min_score,
        )
        return outcome.best

    async def match_spontaneous_utterance(self, transcript: str) -> MatchResult | None:
        tracks = await self.repo.list_tracks(include_blacklisted=False)
        return match_toddler_utterance(transcript, tracks)
