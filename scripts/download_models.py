#!/usr/bin/env python3
"""Download zero-VRAM CPU offline voice models for BaiMao (KWS + Silero VAD + SenseVoice + Matcha TTS)."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import httpx

MODELS = {
    "vad": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
        "filename": "silero_vad.onnx",
        "extract": False,
        "check": "silero_vad.onnx",
    },
    "kws": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01.tar.bz2",
        "filename": "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01.tar.bz2",
        "extract": True,
        "check": "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01/tokens.txt",
    },
    "asr": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2",
        "filename": "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2",
        "extract": True,
        "check": "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/tokens.txt",
    },
    "tts": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/matcha-icefall-zh-baker.tar.bz2",
        "filename": "matcha-icefall-zh-baker.tar.bz2",
        "extract": True,
        "check": "matcha-icefall-zh-baker/tokens.txt",
    },
    "vocoder": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/vocoder-models/vocos-22khz-univ.onnx",
        "filename": "vocos-22khz-univ.onnx",
        "extract": False,
        "check": "vocos-22khz-univ.onnx",
    },
    "kokoro": {
        "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_1.tar.bz2",
        "filename": "kokoro-multi-lang-v1_1.tar.bz2",
        "extract": True,
        "check": "kokoro-multi-lang-v1_1/model.onnx",
    },
}


def download_file(url: str, dest: Path, proxy: str | None = None, retries: int = 3) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    curl_exe = shutil.which("curl.exe") or shutil.which("curl")
    if curl_exe:
        cmd = [curl_exe, "-fL", "--retry", str(retries), "--retry-delay", "2", "--connect-timeout", "20", "-C", "-", "-o", str(tmp), url]
        if proxy:
            cmd.extend(["-x", proxy])
        print(f"Downloading {dest.name} via curl ...", flush=True)
        proc = subprocess.run(cmd, check=False)
        if proc.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            tmp.replace(dest)
            print(f"  Downloaded {dest.name} ({dest.stat().st_size // 1024} KB)", flush=True)
            return
        print(f"  curl failed (code {proc.returncode}), falling back to httpx ...", flush=True)

    for attempt in range(1, retries + 1):
        try:
            print(f"Downloading {dest.name} (attempt {attempt}/{retries}) ...", flush=True)
            client_kwargs = {
                "follow_redirects": True,
                "timeout": httpx.Timeout(connect=20.0, read=120.0, write=30.0, pool=20.0),
                "headers": {"User-Agent": "BaiMao-ModelDownloader/1.0"},
            }
            if proxy:
                client_kwargs["proxy"] = proxy
            with httpx.Client(**client_kwargs) as client:
                with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("Content-Length") or 0)
                    done = 0
                    last_mb = -1
                    with tmp.open("wb") as out:
                        for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                            out.write(chunk)
                            done += len(chunk)
                            mb = done // (1024 * 1024)
                            if mb != last_mb and (mb % 20 == 0 or total == 0):
                                last_mb = mb
                                if total > 0:
                                    print(
                                        f"  {dest.name}: {mb}MB / {total // (1024 * 1024)}MB ({done * 100 // total}%)",
                                        flush=True,
                                    )
            tmp.replace(dest)
            print(f"  Downloaded {dest.name} ({dest.stat().st_size // 1024} KB)", flush=True)
            return
        except Exception as exc:
            print(f"  Attempt {attempt} failed: {exc}", flush=True)
            if attempt == retries:
                raise
            time.sleep(2 * attempt)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download zero-VRAM CPU voice models for BaiMao")
    parser.add_argument("--models-dir", default="models", help="Target models directory")
    parser.add_argument("--proxy", default="", help="Optional HTTP/HTTPS proxy, e.g. http://127.0.0.1:7897")
    parser.add_argument(
        "--only",
        nargs="*",
        choices=list(MODELS.keys()),
        default=list(MODELS.keys()),
        help="Select subset of models to download",
    )
    args = parser.parse_args()

    models_dir = Path(args.models_dir).resolve()
    models_dir.mkdir(parents=True, exist_ok=True)

    for key in args.only:
        spec = MODELS[key]
        check_path = models_dir / spec["check"]
        if check_path.exists():
            print(f"[SKIP] {key} already exists ({check_path})", flush=True)
            continue

        target = models_dir / spec["filename"]
        download_file(spec["url"], target, proxy=args.proxy or None)
        if spec["extract"]:
            print(f"Extracting {target.name} ...", flush=True)
            with tarfile.open(target, "r:bz2") as tf:
                tf.extractall(models_dir)
            target.unlink(missing_ok=True)
        print(f"[OK] {key} ready", flush=True)

    print("\nAll selected zero-VRAM CPU models are ready!", flush=True)


if __name__ == "__main__":
    main()
