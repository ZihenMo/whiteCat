#!/usr/bin/env python3
"""Download 12 clear authentic animal sounds (Wikimedia Commons + Bilibili pure HQ SFX),
extend/trim all clips to 6.0-7.8s with Bluetooth anti-pop pre-roll, gentle fade-in/fade-out,
and -18 LUFS ear-safe loudness normalization into data/assets/sfx/animals/.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import httpx
import numpy as np

from app.media.library import get_ffmpeg_exe, probe_audio_duration

# Each entry: (animal_id, cn_name, list of ("commons", "File:...") or ("url", "https://..."))
ANIMAL_SOURCES: list[tuple[str, str, list[tuple[str, str]]]] = [
    ("dog", "小狗", [("commons", "File:Barking of a dog.ogg"), ("commons", "File:Barking of a dog 2.ogg")]),
    ("cat", "小猫", [("commons", "File:Meow.ogg"), ("commons", "File:Gurren einer Katze.ogg")]),
    ("cow", "奶牛", [("commons", "File:Mudchute cow 1.ogg"), ("commons", "File:Boerlaedje vatches.ogg")]),
    ("sheep", "小羊", [("commons", "File:Sheep bleating.ogg"), ("commons", "File:Sheep bleat.ogg")]),
    ("rooster", "大公鸡", [("commons", "File:Medium rooster crowing.ogg"), ("commons", "File:Rooster crowing.oga")]),
    ("lion", "大狮子", [("commons", "File:Lion raring-sound1TamilNadu178.ogg")]),
    ("bird", "小鸟", [("commons", "File:House Sparrows chirping.ogg"), ("commons", "File:House Sparrow.ogg")]),
    # High-clarity HQ SFX recordings for the 5 upgraded animals
    ("horse", "小马", [("url", "https://www.bilibili.com/video/BV1p689zSEYP"), ("url", "https://www.bilibili.com/video/BV1msaq6YEag")]),
    ("pig", "小猪", [("url", "https://www.bilibili.com/video/BV1ev411B7hz"), ("url", "https://www.bilibili.com/video/BV1s24y1a7eW")]),
    ("frog", "小青蛙", [("url", "https://www.bilibili.com/video/BV1oL411j7uL"), ("url", "https://www.bilibili.com/video/BV1V3411G7nZ")]),
    ("duck", "小鸭子", [("url", "https://www.bilibili.com/video/BV1Z3411z7r2"), ("url", "https://www.bilibili.com/video/BV1UY4y1h77b")]),
    ("elephant", "大象", [("url", "https://www.bilibili.com/video/BV1uWHuz5E7h"), ("url", "https://www.bilibili.com/video/BV17rYr6wEp9")]),
]

HEADERS = {
    "User-Agent": "BaiMaoHomeCompanion/1.0 (https://github.com/baimao-local; mailto:baimao@localhost.local)"
}


def resolve_commons_url(client: httpx.Client, file_title: str) -> str | None:
    r = client.get(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query",
            "format": "json",
            "titles": file_title,
            "prop": "imageinfo",
            "iiprop": "url",
        },
    )
    if r.status_code != 200:
        return None
    pages = r.json().get("query", {}).get("pages", {})
    for page in pages.values():
        ii = page.get("imageinfo")
        if ii and ii[0].get("url"):
            return str(ii[0]["url"])
    return None


def download_via_ytdlp(url: str, tmp_dir: Path, stem: str) -> Path | None:
    import yt_dlp

    out_tmpl = str(tmp_dir / f"{stem}.%(ext)s")
    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": out_tmpl,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 20,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.extract_info(url, download=True)
        for p in tmp_dir.glob(f"{stem}.*"):
            if p.is_file() and p.stat().st_size > 2000:
                return p
    except Exception as exc:
        print(f"  yt-dlp failed for {url}: {exc}")
    return None


def find_best_window(ffmpeg_exe: str, input_path: Path, window_sec: float = 6.8) -> tuple[float, float]:
    """Decode audio to 16kHz mono float32 and locate the clearest non-silent active window."""
    proc = subprocess.run(
        [
            ffmpeg_exe,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(input_path),
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "-ac",
            "1",
            "-ar",
            "16000",
            "pipe:1",
        ],
        capture_output=True,
        timeout=30,
        check=True,
    )
    samples = np.frombuffer(proc.stdout, dtype=np.float32)
    sr = 16000
    total_sec = len(samples) / float(sr)
    if total_sec <= window_sec:
        return 0.0, total_sec

    win_n = int(window_sec * sr)
    step = sr // 4
    best_start = 0
    best_energy = -1.0
    # Avoid first 0.5s on longer video clips in case of intro silence
    start_floor = min(int(0.5 * sr), max(0, len(samples) - win_n))
    for start in range(start_floor, len(samples) - win_n + 1, step):
        seg = samples[start : start + win_n]
        energy = float(np.mean(seg * seg))
        if energy > best_energy:
            best_energy = energy
            best_start = start
    return round(best_start / float(sr), 2), total_sec


def process_to_6_8s_mp3(
    ffmpeg_exe: str,
    raw_path: Path,
    out_path: Path,
    *,
    min_sec: float = 6.2,
    max_sec: float = 7.6,
    preroll_sec: float = 0.22,
    fade_in_sec: float = 0.45,
    fade_out_sec: float = 0.75,
    target_lufs: float = -18.0,
) -> float:
    """Produce a smooth 6.2-7.6s ear-safe stereo MP3 with pre-roll silence and generous fades."""
    target_body = 6.8
    start_sec, raw_dur = find_best_window(ffmpeg_exe, raw_path, window_sec=target_body)

    if raw_dur < min_sec and raw_dur > 0.25:
        gap = 0.55
        reps = 1
        while (raw_dur * reps + gap * (reps - 1)) < min_sec and reps < 6:
            reps += 1
        body_dur = min(max_sec - preroll_sec, raw_dur * reps + gap * (reps - 1))
        total_dur = preroll_sec + body_dur
        fade_out_start = max(preroll_sec + fade_in_sec + 0.2, total_dur - fade_out_sec)

        filter_parts = [f"aevalsrc=0:s=44100:c=stereo:d={preroll_sec:.2f}[pre]"]
        inputs_chain = ["[pre]"]
        for i in range(reps):
            # Soft per-repetition edge fade so repeated calls sound natural
            rep_fo = max(0.1, raw_dur - 0.12)
            filter_parts.append(
                f"[0:a]aformat=sample_rates=44100:channel_layouts=stereo,"
                f"afade=t=in:st=0:d=0.06,afade=t=out:st={rep_fo:.2f}:d=0.12[a{i}]"
            )
            inputs_chain.append(f"[a{i}]")
            if i < reps - 1:
                filter_parts.append(f"aevalsrc=0:s=44100:c=stereo:d={gap:.2f}[g{i}]")
                inputs_chain.append(f"[g{i}]")
        concat_n = len(inputs_chain)
        fc = (
            ";".join(filter_parts)
            + f";{''.join(inputs_chain)}concat=n={concat_n}:v=0:a=1,"
            + f"atrim=0:{total_dur:.2f},"
            + f"afade=t=in:st={preroll_sec:.2f}:d={fade_in_sec:.2f}:curve=qsin,"
            + f"afade=t=out:st={fade_out_start:.2f}:d={fade_out_sec:.2f}:curve=qsin,"
            + f"loudnorm=I={target_lufs:.1f}:TP=-2.0:LRA=11[out]"
        )
        cmd = [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(raw_path),
            "-filter_complex",
            fc,
            "-map",
            "[out]",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "192k",
            str(out_path),
        ]
    else:
        body_dur = min(max_sec - preroll_sec, max(min_sec - preroll_sec, raw_dur))
        total_dur = preroll_sec + body_dur
        fade_out_start = max(preroll_sec + fade_in_sec + 0.2, total_dur - fade_out_sec)
        fc = (
            f"aevalsrc=0:s=44100:c=stereo:d={preroll_sec:.2f}[pre];"
            f"[0:a]atrim=start={start_sec:.2f}:duration={body_dur:.2f},asetpts=PTS-STARTPTS,"
            f"aformat=sample_rates=44100:channel_layouts=stereo[body];"
            f"[pre][body]concat=n=2:v=0:a=1,"
            f"afade=t=in:st={preroll_sec:.2f}:d={fade_in_sec:.2f}:curve=qsin,"
            f"afade=t=out:st={fade_out_start:.2f}:d={fade_out_sec:.2f}:curve=qsin,"
            f"loudnorm=I={target_lufs:.1f}:TP=-2.0:LRA=11[out]"
        )
        cmd = [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(raw_path),
            "-filter_complex",
            fc,
            "-map",
            "[out]",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "192k",
            str(out_path),
        ]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed for {raw_path.name}: {proc.stderr[-300:]}")
    return probe_audio_duration(out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download & normalize 6-8s smooth animal sounds")
    parser.add_argument("--out", default="data/assets/sfx/animals", help="Output folder")
    parser.add_argument("--force", action="store_true", help="Re-download and re-process all files")
    parser.add_argument("--only", nargs="*", default=[], help="Only process specific animal IDs")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = get_ffmpeg_exe()
    if not ffmpeg_exe:
        raise SystemExit("ffmpeg not found")

    only_set = set(args.only)
    tmp_dir = Path(tempfile.mkdtemp(prefix="baimao_animals_"))
    try:
        with httpx.Client(timeout=30.0, headers=HEADERS, follow_redirects=True) as client:
            for animal_id, cn_name, candidates in ANIMAL_SOURCES:
                if only_set and animal_id not in only_set:
                    continue
                out_mp3 = out_dir / f"{animal_id}.mp3"
                if out_mp3.exists() and not args.force:
                    dur = probe_audio_duration(out_mp3)
                    print(f"[SKIP] {animal_id} ({cn_name}): {out_mp3.name} ({dur}s)")
                    continue

                downloaded: Path | None = None
                used_label = ""
                for kind, ref in candidates:
                    if kind == "commons":
                        time.sleep(0.35)
                        url = resolve_commons_url(client, ref)
                        if not url:
                            continue
                        ext = Path(ref).suffix or ".ogg"
                        raw_file = tmp_dir / f"{animal_id}{ext}"
                        resp = client.get(url)
                        if resp.status_code == 200 and len(resp.content) > 2000:
                            raw_file.write_bytes(resp.content)
                            downloaded = raw_file
                            used_label = ref
                            break
                    elif kind == "url":
                        downloaded = download_via_ytdlp(ref, tmp_dir, animal_id)
                        if downloaded:
                            used_label = ref
                            break

                if not downloaded:
                    print(f"[MISS] {animal_id} ({cn_name}): no candidate downloaded")
                    continue

                dur = process_to_6_8s_mp3(ffmpeg_exe, downloaded, out_mp3)
                print(
                    f"[OK]   {animal_id:8s} ({cn_name}) <- {used_label} => {dur:.2f}s ({out_mp3.stat().st_size // 1024}KB)",
                    flush=True,
                )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
