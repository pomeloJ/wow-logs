#!/usr/bin/env python3
"""Build 冒險影片 (filmer/) into one Windows program: dist/AdventureFilm-windows-x64.exe.

It makes a party's replay into a film on the computer it runs on (filmer/adventurefilm/core.py). The
program carries its own ffmpeg, taken from this computer when it is built: the one on PATH, or
--ffmpeg <path to ffmpeg.exe>. A smaller ffmpeg (an "essentials" build) makes a smaller program.

    python scripts/build-film.py
    python scripts/build-film.py --ffmpeg C:\tools\ffmpeg\bin\ffmpeg.exe

Needs, in the Python that runs this:  python -m pip install pyinstaller -r filmer/requirements.txt
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ffmpeg", help="the ffmpeg.exe to put inside (default: the one on PATH)")
    args = ap.parse_args()
    if sys.platform != "win32":
        sys.exit("this build is made on Windows")
    ff = args.ffmpeg or shutil.which("ffmpeg")
    if not ff or not os.path.exists(ff):
        sys.exit("no ffmpeg found: install one or pass --ffmpeg")
    ff = os.path.realpath(ff)
    pkg = ROOT / "filmer" / "adventurefilm"
    icon = ROOT / "agent" / "adventuresync" / "assets" / "icon.ico"
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onefile",
                    "--name", "AdventureFilm", "--paths", str(ROOT / "filmer"), "--icon", str(icon),
                    "--add-data", f"{pkg / 'shim.js'};adventurefilm", "--add-data", f"{icon};.", "--add-binary", f"{ff};.",
                    "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build" / "film"), "--specpath", str(ROOT / "build" / "film"),
                    str(ROOT / "filmer" / "AdventureFilm.pyw")], check=True)
    out = ROOT / "dist" / "AdventureFilm-windows-x64.exe"
    shutil.move(ROOT / "dist" / "AdventureFilm.exe", out)
    print(f"built {out} ({out.stat().st_size / 1048576:.0f} MB, with {ff})")


if __name__ == "__main__":
    main()
