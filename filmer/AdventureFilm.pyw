"""Start the window. Built into one file by scripts/build-film.py.

Without a window, for trying it out or for a script:
    AdventureFilm --make <page address> <folder> [1080p|720p] [seconds from the start]
what happens is written to film.log in that folder (a windowed program has nowhere to print)."""
import os
import sys

if len(sys.argv) > 3 and sys.argv[1] == "--make":
    from adventurefilm import core
    url, folder = sys.argv[2:4]
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "film.log"), "a", encoding="utf-8") as log:
        def tell(at):
            if at["stage"] != "film" or at["frames"] % 900 == 0:
                print(at, file=log, flush=True)
        try:
            core.make(url, folder, sys.argv[4] if len(sys.argv) > 4 else "1080p", tell, seconds=float(sys.argv[5]) if len(sys.argv) > 5 else None)
        except Exception as e:
            print(f"failed: {type(e).__name__}: {e}", file=log, flush=True)
            sys.exit(1)
else:
    from adventurefilm.gui import main
    main()
