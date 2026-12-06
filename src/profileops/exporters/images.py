"""Smaller copies of the site's raster figures, for `srcset`.

A figure is kept as dropped into assets/ (the full-size fallback); next to it go
WebP copies at the widths in WIDTHS that are narrower than the original. The copies
carry no metadata (Pillow writes no EXIF unless asked) and are written only into
the build output, so the data workspace is never touched.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

# Common needs: 400 px column at 1x/2x (desktop), ~360 px at 1.75x/3x (phones).
WIDTHS = (480, 640, 800, 960, 1200)
RASTER = {".jpg", ".jpeg", ".png", ".webp"}


def variants(assets: Path | None, out: Path, images: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Write the copies under out/assets/ and describe them by image path (relative to assets/):
    {"width": W, "height": H, "srcset": [(w, "dir/name-w.webp"), ...]}."""
    from PIL import Image

    result: dict[str, dict[str, Any]] = {}
    if assets is None:
        return result
    root = assets.resolve()
    for rel in sorted(set(images)):
        src = (assets / rel).resolve()
        if src.suffix.lower() not in RASTER or not src.is_file() or not src.is_relative_to(root):
            continue
        try:
            with Image.open(src) as im:
                im.load()
                width, height = im.size
                entry: dict[str, Any] = {"width": width, "height": height, "srcset": []}
                for w in WIDTHS:
                    if w >= width:
                        break
                    name = Path(rel).with_name(f"{Path(rel).stem}-{w}.webp").as_posix()
                    dest = out / "assets" / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    small = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB")
                    small = small.resize((w, round(height * w / width)), Image.Resampling.LANCZOS)
                    small.save(dest, "WEBP", quality=82, method=6)
                    entry["srcset"].append((w, name))
        except OSError:
            continue  # not an image Pillow can read: served as is, without copies
        result[rel] = entry
    return result
