"""按 USB 序列号持久化逻辑光标，避免重复会话时与物理指针脱节。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

_CACHE_DIR = Path.home() / ".cache" / "gov-edf-agent" / "cursor"


def _path(serial: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in serial) or "default"
    return _CACHE_DIR / f"{safe}.json"


def load(
    serial: str,
    screen_width: int,
    screen_height: int,
) -> Optional[tuple[int, int]]:
    path = _path(serial)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        x = int(data["x"])
        y = int(data["y"])
        w = int(data.get("width", screen_width))
        h = int(data.get("height", screen_height))
        if w != screen_width or h != screen_height:
            return None
        x = max(0, min(screen_width, x))
        y = max(0, min(screen_height, y))
        return x, y
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save(
    serial: str,
    x: int,
    y: int,
    screen_width: int,
    screen_height: int,
) -> None:
    path = _path(serial)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "x": int(x),
        "y": int(y),
        "width": int(screen_width),
        "height": int(screen_height),
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def clear(serial: str) -> None:
    path = _path(serial)
    if path.is_file():
        path.unlink()
