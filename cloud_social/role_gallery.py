"""Optional private, compact index for explicit character questions only."""
from __future__ import annotations

import base64
from io import BytesIO
import json
from pathlib import Path
import re

from PIL import Image

IDENTIFY = re.compile(
    r"(?:请|帮我|麻烦)?(?:识别(?:一下|下)?(?:这张图里的|图中|这个)?角色|角色识别|"
    r"(?:这|这位|这个|这张图|这张图片|图里|图中|图片里|图片中|这张图里|这张图中|"
    r"这个角色|这位角色|图里的角色|图中的角色)(?:是谁|是(?:东方的?)?哪[个位]角色))[吗呀啊呢？?！!。~～]*"
)
NAME = re.compile(r"[\u3400-\u9fff·]{1,32}")


def signature(data: str) -> int | None:
    """Fingerprint only the normalized, bounded JPEG already used for vision."""
    prefix = "data:image/jpeg;base64,"
    if not isinstance(data, str) or not data.startswith(prefix) or len(data) > 2_000_000:
        return None
    try:
        raw = base64.b64decode(data[len(prefix):], validate=True)
        with Image.open(BytesIO(raw), formats=["JPEG"]) as im:
            if max(im.size) > 768 or min(im.size) < 48:
                return None
            small = im.convert("L").resize((17, 16), Image.Resampling.LANCZOS)
            if small.getextrema()[1] - small.getextrema()[0] < 40:
                return None
            pixels = list(small.tobytes())
        value = 0
        for i in range(16 * 17):
            if i % 17 < 16:
                value = (value << 1) | (pixels[i] > pixels[i + 1])
        return value if 32 <= value.bit_count() <= 224 else None
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


class RoleGallery:
    def __init__(self, entries=(), cards=""):
        self.entries = tuple(entries)
        self.cards = cards

    @classmethod
    def load(cls, path: Path):
        try:
            if path.stat().st_size > 1_000_000:
                return cls()
            doc = json.loads(path.read_text(encoding="utf-8"))
            if doc.get("version") != 1 or not isinstance(doc.get("cards"), str):
                return cls()
            rows = doc["entries"]
            if not isinstance(rows, list) or len(rows) > 5000:
                return cls()
            entries = []
            for key, name in rows:
                if not re.fullmatch("[0-9a-f]{64}", key) or not NAME.fullmatch(name):
                    return cls()
                entries.append((int(key, 16), name))
            return cls(entries, doc["cards"][:4000])
        except (OSError, AttributeError, ValueError, KeyError, TypeError):
            return cls()

    def lookup(self, data: str) -> str:
        if not self.entries:
            return ""
        query = signature(data)
        if query is None:
            return ""
        near = [((key ^ query).bit_count(), name) for key, name in self.entries]
        distance, name = min(near)
        if distance > 3 or any(d <= distance + 8 and other != name for d, other in near):
            return ""
        return name
