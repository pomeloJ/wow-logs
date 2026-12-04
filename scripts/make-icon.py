#!/usr/bin/env python3
"""Make the web pages' icons from scripts/icon-source.png: the orange cat, painted as a rounded square.

The picture has white corners, so it is cut out with a rounded mask (transparent corners). Below
48 px the whole cat turns into an orange blur, so the small sizes show only its face (eyes, nose,
mouth), which still reads at 16 px.

Writes server/app/icons/: favicon.ico, icon-32.png, icon-192.png, icon-512.png and
apple-touch-icon.png (180 px, square: the phone rounds it itself). The sync program keeps its own
icon, the compass (scripts/make-app-icon.py).

    python scripts/make-icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SOURCE = Path(__file__).resolve().parent / "icon-source.png"
WEB = ROOT / "server" / "app" / "icons"
N = 1024
EDGE, RADIUS = 4, 228           # where the painted rounded square lies in the picture scaled to 1024 px
FACE = (245, 285, 825, 865)     # the face, for the small sizes


def rounded(img: Image.Image, inset: int, radius: int) -> Image.Image:
    """The picture with everything outside a rounded square transparent (drawn 4x, smooth edges)."""
    s = img.width
    mask = Image.new("L", (s * 4, s * 4), 0)
    ImageDraw.Draw(mask).rounded_rectangle((inset * 4, inset * 4, (s - inset) * 4 - 1, (s - inset) * 4 - 1),
                                           radius=radius * 4, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask.resize((s, s), Image.LANCZOS))
    return out


def pictures() -> tuple:
    src = Image.open(SOURCE).convert("RGB").resize((N, N), Image.LANCZOS)
    whole = rounded(src, EDGE, RADIUS)
    face = src.crop(FACE)
    face = rounded(face, 0, round(face.width * 0.2))
    # the whole cat on a square filled to the edges (no white corners), for a phone's home screen
    full = src.crop((EDGE + 30, EDGE + 30, N - EDGE - 30, N - EDGE - 30))
    return whole, face, full


def sized(whole: Image.Image, face: Image.Image, s: int) -> Image.Image:
    return (face if s < 48 else whole).resize((s, s), Image.LANCZOS)


def main() -> None:
    whole, face, full = pictures()
    WEB.mkdir(parents=True, exist_ok=True)
    web = [16, 32, 48]
    frames = [sized(whole, face, s) for s in web]
    frames[-1].save(WEB / "favicon.ico", sizes=[(s, s) for s in web], append_images=frames[:-1])
    sized(whole, face, 32).save(WEB / "icon-32.png")
    for s in (192, 512):
        sized(whole, face, s).save(WEB / f"icon-{s}.png")
    full.resize((180, 180), Image.LANCZOS).save(WEB / "apple-touch-icon.png")
    print("wrote", WEB)


if __name__ == "__main__":
    main()
