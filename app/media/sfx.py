"""Local animal SFX library with toddler-friendly Chinese & onomatopoeia matching."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from app.config import AppConfig
from app.media.library import probe_audio_duration
from app.media.pinyin_utils import clean_text, fuzzy_syllable, to_pinyin_tokens


class SfxLibrary:
    """Manages local real animal sound clips in data/assets/sfx/animals/."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._catalog: list[dict[str, Any]] = self._load_catalog()

    @property
    def animals_dir(self) -> Path:
        return self.config.assets_dir / "sfx" / "animals"

    def _load_catalog(self) -> list[dict[str, Any]]:
        catalog_file = Path(__file__).resolve().parent / "animals_catalog.json"
        if not catalog_file.exists():
            return []
        return json.loads(catalog_file.read_text(encoding="utf-8"))

    def list_animals(self, *, only_available: bool = False) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for entry in self._catalog:
            file_path = self.animals_dir / entry["filename"]
            available = file_path.exists() and file_path.stat().st_size > 1000
            if only_available and not available:
                continue
            item = {
                **entry,
                "audio_path": str(file_path.resolve()) if available else None,
                "available": available,
                "duration_sec": probe_audio_duration(file_path) if available else 0.0,
            }
            out.append(item)
        return out

    def get_animal(self, animal_id: str) -> dict[str, Any] | None:
        key = animal_id.strip().lower()
        for item in self.list_animals():
            if item["id"] == key:
                return item
        return None

    def match_animal(self, text: str) -> dict[str, Any] | None:
        """Match spoken text (animal name OR toddler onomatopoeia like '汪汪'/'嘎嘎') to an animal."""
        cleaned = clean_text(text)
        if not cleaned:
            return None
        q_fuzzy = "".join(fuzzy_syllable(t) for t in to_pinyin_tokens(cleaned))

        animals = self.list_animals()
        # Pass 1: Direct substring match on canonical name or aliases (longest alias wins)
        best: tuple[int, dict[str, Any]] | None = None
        for item in animals:
            candidates = [item["name"], *(item.get("aliases") or [])]
            for alias in candidates:
                a_clean = clean_text(alias)
                if a_clean and a_clean in cleaned:
                    weight = len(a_clean) * 10 + (2 if item["available"] else 0)
                    if best is None or weight > best[0]:
                        best = (weight, item)
        if best is not None:
            return best[1]

        # Pass 2: Fuzzy pinyin match (e.g., '汪汪' / '小够' / '大像')
        if len(q_fuzzy) >= 2:
            for item in animals:
                candidates = [item["name"], *(item.get("aliases") or [])]
                for alias in candidates:
                    a_tokens = to_pinyin_tokens(alias)
                    if len(a_tokens) < 2:
                        continue
                    a_fuzzy = "".join(fuzzy_syllable(t) for t in a_tokens)
                    if a_fuzzy and a_fuzzy in q_fuzzy:
                        return item
        return None

    def pick_random_animal(self, exclude_ids: list[str] | None = None) -> dict[str, Any] | None:
        available = self.list_animals(only_available=True)
        if not available:
            return None
        excluded = set(exclude_ids or [])
        pool = [a for a in available if a["id"] not in excluded]
        if not pool:
            pool = available
        return random.choice(pool)

    def build_quiz_choices(self, target_id: str, count: int = 4) -> list[dict[str, Any]]:
        """Build 4 visual choices (always including target) for parent/toddler tap-to-guess UI."""
        available = self.list_animals(only_available=True)
        target = next((a for a in available if a["id"] == target_id), None)
        if not target:
            return []
        others = [a for a in available if a["id"] != target_id]
        random.shuffle(others)
        picks = [target, *others[: max(0, count - 1)]]
        random.shuffle(picks)
        return [{"id": a["id"], "name": a["name"], "emoji": a["emoji"]} for a in picks]
