from __future__ import annotations

import os
import random
from itertools import cycle
from typing import Optional, List

from config import IMAGES_DIR

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

_cycle_iter = None
_cycle_files_snapshot: tuple[str, ...] = ()


def _resolve_media_dir() -> str | None:
    path = os.path.abspath(IMAGES_DIR)
    if os.path.isdir(path):
        return path
    return None


def list_media_files() -> List[str]:
    media_dir = _resolve_media_dir()
    if not media_dir:
        return []

    files: List[str] = []
    for name in sorted(os.listdir(media_dir)):
        ext = os.path.splitext(name)[1].lower()
        if ext in _IMAGE_EXTS:
            files.append(os.path.join(media_dir, name))
    return files


def next_juanito_image() -> Optional[str]:
    global _cycle_iter, _cycle_files_snapshot

    files = list_media_files()
    if not files:
        return None

    current_snapshot = tuple(files)

    if _cycle_iter is None or _cycle_files_snapshot != current_snapshot:
        _cycle_files_snapshot = current_snapshot
        _cycle_iter = cycle(files)

    return next(_cycle_iter)


def random_juanito_image() -> Optional[str]:
    files = list_media_files()
    if not files:
        return None
    return random.choice(files)
