"""An experiment: Blender's pictures (render.py), the flat layer and the sounds (dump.py) joined into a film.

    python join.py OUT [PICTURES=eevee] [FILM=film.mp4]
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from adventurefilm import core  # noqa: E402

out = os.path.abspath(sys.argv[1])
pics = sys.argv[2] if len(sys.argv) > 2 else "eevee"
film = os.path.join(out, sys.argv[3] if len(sys.argv) > 3 else "film.mp4")
ff = core.ffmpeg()
s = json.load(open(os.path.join(out, "sounds.json"), encoding="utf-8"))
first = min(int(n[:6]) for n in os.listdir(os.path.join(out, pics)) if n.endswith(".png"))
wav = os.path.join(out, "sound.wav")
core.mix(ff, s["sounds"], s["v0"], s["frames"] / 30, wav)
subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", "30", "-start_number", str(first), "-i", os.path.join(out, pics, "%06d.png"),
                "-framerate", "30", "-start_number", str(first), "-i", os.path.join(out, "hud", "%06d.png"), "-i", wav,
                "-filter_complex", "[1:v]scale=1280:720[h];[0:v][h]overlay=format=auto,format=yuv420p[v]", "-map", "[v]", "-map", "2:a",
                "-c:v", "libx264", "-crf", "17", "-preset", "medium", "-c:a", "aac", "-b:a", "192k", "-shortest", film], check=True)
print(film)
