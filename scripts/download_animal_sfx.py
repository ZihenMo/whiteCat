#!/usr/bin/env python3
"""Download 12 authentic open-licensed animal sounds from Wikimedia Commons, trim/pad to 3-5s,
and loudness-normalize (-16 LUFS) into data/assets/sfx/animals/.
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

# Curated authentic biological recordings from Wikimedia Commons (File:<title>)
ANIMAL_SOURCES: list[tuple[str, str, list[str]]] = [
    ("dog", "小狗", ["File:Barking of a dog.ogg", "File:Barking of a dog 2.ogg"]),
    ("cat", "小猫", ["File:Meow.ogg", "File:Gurren einer Katze.ogg"]),
    ("cow", "奶牛", ["File:Mudchute cow 1.ogg", "File:Boerlaedje vatches.ogg"]),
    ("sheep", "小羊", ["File:Sheep bleating.ogg", "File:Sheep bleat.ogg"]),
    ("duck", "小鸭子", ["File:Anas platyrhynchos - Mallard XC62258.mp3", "File:Pekin duck & mallard.ogg"]),
    ("rooster", "大公鸡", ["File:Medium rooster crowing.ogg", "File:Rooster crowing.oga"]),
    ("elephant", "大象", ["File:Elephant voice - trumpeting.ogg"]),
    ("lion", "大狮子", ["File:Lion raring-sound1TamilNadu178.ogg"]),
    ("frog", "小青蛙", ["File:Frogs croak calling chorus at night.ogg", "File:Single Frog Croak.oga"]),
    ("horse", "小马", ["File:Wiehern.ogg", "File:Mares-Prefer-the-Voices-of-Highly-Fertile-Stallions-pone.0118468.s003.oga"]),
    ("pig", "小猪", ["File:Pig grunt - Erdie.ogg"]),
    ("bird", "小鸟", ["File:House Sparrows chirping.ogg", "File:House Sparrow.ogg"]),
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


def find_best_window(ffmpeg_exe: str, input_path: Path, window_sec: float = 4.0) -> tuple[float, float]:
    """Decode audio to 16kHz mono float32 and locate the most active non-silent window."""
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
    step = sr // 4  # 0.25s step
    best_start = 0
    best_energy = -1.0
    for start in range(0, len(samples) - win_n + 1, step):
        seg = samples[start : start + win_n]
        energy = float(np.mean(seg * seg))
        if energy > best_energy:
            best_energy = energy
            best_start = start
    return round(best_start / float(sr), 2), total_sec


def process_to_3_5s_mp3(
    ffmpeg_exe: str,
    raw_path: Path,
    out_path: Path,
    *,
    min_sec: float = 3.0,
    max_sec: float = 4.6,
    target_lufs: float = -16.0,
) -> float:
    """Trim long clips to their clearest 4.2s window, or gently repeat short (<3s) clips to 3.2-4.6s."""
    start_sec, raw_dur = find_best_window(ffmpeg_exe, raw_path, window_sec=4.2)

    if raw_dur < min_sec and raw_dur > 0.25:
        # Repeat twice (or three times if <1.2s) with a clean 0.40s natural gap so toddler hears clearly
        gap = 0.40
        reps = 3 if (raw_dur * 2 + gap) < min_sec else 2
        total_est = min(max_sec, raw_dur * reps + gap * (reps - 1))
        fade_out_start = max(0.2, total_est - 0.25)

        # Build filter_complex concatenating clip + silence gap
        inputs_chain = []
        filter_parts = []
        for i in range(reps):
            filter_parts.append(f"[0:a]aformat=sample_rates=44100:channel_layouts=stereo[a{i}]")
            inputs_chain.append(f"[a{i}]")
            if i < reps - 1:
                filter_parts.append(f"aevalsrc=0:s=44100:c=stereo:d={gap}[g{i}]")
                inputs_chain.append(f"[g{i}]")
        concat_n = len(inputs_chain)
        fc = (
            ";".join(filter_parts)
            + f";{''.join(inputs_chain)}concat=n={concat_n}:v=0:a=1,"
            + f"atrim=0:{total_est:.2f},"
            + f"afade=t=in:st=0:d=0.06,afade=t=out:st={fade_out_start:.2f}:d=0.25,"
            + f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=11[out]"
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
        clip_dur = min(max_sec, max(min_sec, raw_dur))
        fade_out_start = max(0.2, clip_dur - 0.28)
        af = (
            f"afade=t=in:st=0:d=0.08,"
            f"afade=t=out:st={fade_out_start:.2f}:d=0.28,"
            f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=11"
        )
        cmd = [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{start_sec:.2f}",
            "-t",
            f"{clip_dur:.2f}",
            "-i",
            str(raw_path),
            "-vn",
            "-af",
            af,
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
    parser = argparse.ArgumentParser(description="Download & normalize 3-5s authentic animal sounds")
    parser.add_argument("--out", default="data/assets/sfx/animals", help="Output folder")
    parser.add_argument("--force", action="store_true", help="Re-download existing files")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = get_ffmpeg_exe()
    if not ffmpeg_exe:
        raise SystemExit("ffmpeg not found")

    tmp_dir = Path(tempfile.mkdtemp(prefix="baimao_animals_"))
    try:
        with httpx.Client(timeout=30.0, headers=HEADERS, follow_redirects=True) as client:
            for animal_id, cn_name, candidates in ANIMAL_SOURCES:
                out_mp3 = out_dir / f"{animal_id}.mp3"
                if out_mp3.exists() and not args.force:
                    dur = probe_audio_duration(out_mp3)
                    print(f"[SKIP] {animal_id} ({cn_name}): {out_mp3.name} ({dur}s)")
                    continue

                downloaded = None
                used_title = ""
                for title in candidates:
                    time.sleep(0.35)
                    url = resolve_commons_url(client, title)
                    if not url:
                        continue
                    ext = Path(title).suffix or ".ogg"
                    raw_file = tmp_dir / f"{animal_id}{ext}"
                    resp = client.get(url)
                    if resp.status_code == 200 and len(resp.content) > 2000:
                        raw_file.write_bytes(resp.content)
                        downloaded = raw_file
                        used_title = title
                        break

                if not downloaded:
                    print(f"[MISS] {animal_id} ({cn_name}): no candidate downloaded")
                    continue

                dur = process_to_3_5s_mp3(ffmpeg_exe, downloaded, out_mp3)
                print(f"[OK]   {animal_id:8s} ({cn_name}) <- {used_title} => {dur:.2f}s ({out_mp3.stat().st_size//1024}KB)")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
