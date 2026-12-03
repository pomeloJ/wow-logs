#!/usr/bin/env python3
"""Make the icons from scripts/icon-source.jpg: the orange cat, painted as a rounded square.

The picture is a JPEG with white corners, so it is cut out with a rounded mask (transparent
corners). Below 48 px the whole cat turns into an orange blur, so the small sizes show only its
face (eyes, nose, mouth), which still reads at 16 px.

Writes, for the sync program, agent/adventuresync/assets/icon.png and icon-16/32/48.png (the
window's icon: Tk cannot read the .ico Pillow writes, whose pictures are stored as PNG) and
icon.ico (the Windows program's, 16 to 256 px); and, for the web pages, server/app/icons/:
favicon.ico, icon-32.png, icon-192.png, icon-512.png and apple-touch-icon.png (180 px, square:
the phone rounds it itself).

    python scripts/make-icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SOURCE = Path(__file__).resolve().parent / "icon-source.jpg"
APP = ROOT / "agent" / "adventuresync" / "assets"
WEB = ROOT / "server" / "app" / "icons"
N = 1024
EDGE, RADIUS = 14, 190          # where the painted rounded square lies in the 1024 px picture
FACE = (230, 250, 830, 850)     # the face, for the small sizes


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
    APP.mkdir(parents=True, exist_ok=True)
    WEB.mkdir(parents=True, exist_ok=True)
    sized(whole, face, 256).save(APP / "icon.png")
    for s in (16, 32, 48):
        sized(whole, face, s).save(APP / f"icon-{s}.png")
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [sized(whole, face, s) for s in sizes]
    frames[-1].save(APP / "icon.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])

    web = [16, 32, 48]
    frames = [sized(whole, face, s) for s in web]
    frames[-1].save(WEB / "favicon.ico", sizes=[(s, s) for s in web], append_images=frames[:-1])
    sized(whole, face, 32).save(WEB / "icon-32.png")
    for s in (192, 512):
        sized(whole, face, s).save(WEB / f"icon-{s}.png")
    full.resize((180, 180), Image.LANCZOS).save(WEB / "apple-touch-icon.png")
    print("wrote", APP, "and", WEB)


if __name__ == "__main__":
    main()
