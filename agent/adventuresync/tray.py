"""One program at a time, and its icon by the clock (the system tray) while its window is closed.

One at a time: the program that runs listens on a port of this computer only (127.0.0.1) and
writes the port in ~/.adventuresync/instance.json. One opened after it asks that port first;
when someone answers, it asks it to show its window and closes itself. So opening the program
again brings the one by the clock back instead of starting a second that would sync the same
files twice. A newer version opened (an update, or by hand) is the exception: it asks the older
one to quit, waits for it, and takes over.

The tray icon is Windows' only (pystray); elsewhere, or without pystray, closing the window
quits as it always did.
"""
import json
import logging
import socket
import threading
import time
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("adventuresync")
HELLO = "AdventureSync"


def _numbers(version: str):
    try:
        return tuple(int(n) for n in str(version).split("."))
    except ValueError:
        return ()


def _ask(port: int, what: str, timeout: float = 2.0) -> Optional[str]:
    """Send one line to the program on that port; its answer (the version it is), or None."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.sendall((what + "\n").encode())
            got = s.recv(200).decode(errors="replace").strip().split()
            return got[1] if len(got) == 2 and got[0] == HELLO else None
    except OSError:
        return None


class Instance:
    """The claim of being the one program running. `claim()` -> True: this one runs (and listens
    for what later ones ask); False: another one runs and was asked to show itself."""

    def __init__(self, home: Path, version: str):
        self.file = home / "instance.json"
        self.version = version
        self.server: Optional[socket.socket] = None
        self.on_show: Callable[[], None] = lambda: None
        self.on_quit: Callable[[], None] = lambda: None

    def _other(self) -> Optional[int]:
        try:
            port = int(json.loads(self.file.read_text(encoding="utf-8"))["port"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return port if 0 < port < 65536 else None

    def claim(self) -> bool:
        port = self._other()
        theirs = _ask(port, "hello") if port else None
        if theirs is not None:
            if _numbers(self.version) > _numbers(theirs):
                log.info("an older AdventureSync (%s) is running: asking it to quit", theirs)
                _ask(port, "quit")
                for _ in range(100):                    # up to 10 s for it to stop syncing and close
                    time.sleep(0.1)
                    if _ask(port, "hello", 0.5) is None:
                        break
                else:
                    log.warning("the older AdventureSync did not quit; running beside it")
            else:
                _ask(port, "show")
                return False
        self._listen()
        return True

    def _listen(self) -> None:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            s.listen(4)
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps({"port": s.getsockname()[1]}), encoding="utf-8")
        except OSError as e:                             # cannot listen: still runs, only not one at a time
            log.warning("could not claim the one running program (%s)", e)
            return
        self.server = s
        threading.Thread(target=self._serve, name="instance", daemon=True).start()

    def _serve(self) -> None:
        while self.server:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                try:
                    conn.settimeout(2)
                    what = conn.recv(100).decode(errors="replace").strip()
                    conn.sendall(f"{HELLO} {self.version}\n".encode())
                except OSError:
                    continue
            if what == "show":
                self.on_show()
            elif what == "quit":
                self.on_quit()

    def release(self) -> None:
        """No longer the one (closing, or handing over to a new version just opened)."""
        s, self.server = self.server, None
        if s:
            try:
                mine = s.getsockname()[1]
                s.close()
            except OSError:
                mine = None
            try:
                if mine and self._other() == mine:       # not one a newer program has written since
                    self.file.unlink(missing_ok=True)
            except OSError:
                pass


class Tray:
    """The icon by the clock: clicked (or 開啟), the window comes back; 結束, the program quits.
    `ok` False when there is none here (not Windows, or pystray missing): the window then quits on close."""

    def __init__(self, image_path: Path, on_open: Callable[[], None], on_quit: Callable[[], None]):
        self.icon = None
        self.ok = False
        self._told = False
        try:
            import sys
            if not sys.platform.startswith("win"):
                return
            import pystray
            from PIL import Image
            image = Image.open(image_path)
            image.load()
        except Exception as e:                            # noqa: BLE001  (no tray: the old way)
            log.info("no tray icon here (%s): closing the window quits", e)
            return
        menu = pystray.Menu(pystray.MenuItem("開啟 AdventureSync", lambda *_: on_open(), default=True),
                            pystray.MenuItem("結束", lambda *_: on_quit()))
        self.icon = pystray.Icon("AdventureSync", image, "AdventureSync", menu)
        self.icon.run_detached()
        self.ok = True

    def status(self, text: str) -> None:
        """What the mouse over the icon says."""
        if self.icon:
            try:
                self.icon.title = f"AdventureSync・{text}"[:120]
            except Exception:                             # noqa: BLE001
                pass

    def hidden(self, tell: bool = True) -> None:
        """The window just went to the tray: said once a run, so it is not taken for closed
        (tell False: it was just said in a window, so not again by the clock this run)."""
        if not tell:
            self._told = True
        if self.icon and not self._told:
            self._told = True
            try:
                self.icon.notify("AdventureSync 縮到右下角了，同步會繼續。點這個圖示可以叫回視窗，右鍵選「結束」才會關掉。", "AdventureSync")
            except Exception:                             # noqa: BLE001
                pass

    def notify(self, text: str, title: str = "AdventureSync") -> bool:
        """A balloon by the clock (Windows' notification). False when there is no icon to say it by."""
        if not self.icon:
            return False
        try:
            self.icon.notify(text[:250], title[:60])
            return True
        except Exception:                                 # noqa: BLE001
            return False

    def stop(self) -> None:
        if self.icon:
            try:
                self.icon.stop()
            except Exception:                             # noqa: BLE001
                pass
            self.icon = None
