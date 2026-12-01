"""The window: a page's address, where to keep the film, how sharp, and a bar that says how far it is."""
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from . import __version__, core

KEPT = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "AdventureFilm", "settings.json")


def kept() -> dict:
    try:
        return json.load(open(KEPT, encoding="utf-8"))
    except Exception:
        return {}


def keep(what: dict) -> None:
    try:
        os.makedirs(os.path.dirname(KEPT), exist_ok=True)
        json.dump(what, open(KEPT, "w", encoding="utf-8"), ensure_ascii=False)
    except OSError:
        pass                                             # not kept: asked again next time


def clock(seconds: float) -> str:
    m, s = divmod(int(max(0, seconds)), 60)
    return f"{m} 分 {s:02d} 秒" if m else f"{s} 秒"


def main() -> None:
    was = kept()
    root = tk.Tk()
    root.title(f"冒險影片 {__version__}")
    root.resizable(False, False)
    try:
        root.iconbitmap(core.resource("icon.ico"))
    except Exception:
        pass
    pad = {"padx": 12, "pady": 6}
    box = ttk.Frame(root, padding=14)
    box.grid()
    url = tk.StringVar(value=was.get("url", ""))
    folder = tk.StringVar(value=was.get("folder") or os.path.join(os.path.expanduser("~"), "Videos"))
    size = tk.StringVar(value=was.get("size") if was.get("size") in core.SIZES else "1080p")
    said = tk.StringVar(value="貼上冒險頁的網址，按「開始製作」。")
    ttk.Label(box, text="冒險頁網址").grid(row=0, column=0, sticky="w", **pad)
    entry = ttk.Entry(box, textvariable=url, width=62)
    entry.grid(row=0, column=1, columnspan=2, sticky="we", **pad)
    ttk.Label(box, text="存到").grid(row=1, column=0, sticky="w", **pad)
    ttk.Entry(box, textvariable=folder, width=50).grid(row=1, column=1, sticky="we", **pad)
    pick = ttk.Button(box, text="選資料夾…", command=lambda: folder.set(filedialog.askdirectory(initialdir=folder.get()) or folder.get()))
    pick.grid(row=1, column=2, sticky="e", **pad)
    ttk.Label(box, text="畫質").grid(row=2, column=0, sticky="w", **pad)
    sizes = ttk.Frame(box)
    sizes.grid(row=2, column=1, sticky="w", **pad)
    radios = [ttk.Radiobutton(sizes, text=text, value=key, variable=size) for key, text in (("1080p", "1080p（清楚，檔案較大）"), ("720p", "720p（較快，檔案較小）"))]
    for r in radios:
        r.pack(side="left", padx=(0, 16))
    bar = ttk.Progressbar(box, maximum=1000, length=560)
    bar.grid(row=3, column=0, columnspan=3, sticky="we", **pad)
    ttk.Label(box, textvariable=said, wraplength=560, justify="left").grid(row=4, column=0, columnspan=3, sticky="w", **pad)
    acts = ttk.Frame(box)
    acts.grid(row=5, column=0, columnspan=3, sticky="e", **pad)
    show = ttk.Button(acts, text="打開資料夾", command=lambda: os.startfile(folder.get()) if sys.platform == "win32" else subprocess.run(["open", folder.get()]))
    go = ttk.Button(acts, text="開始製作")
    show.pack(side="left", padx=(0, 8))
    go.pack(side="left")

    news: "queue.Queue[dict]" = queue.Queue()
    state = {"busy": False, "stop": False}

    def work(address: str, where: str, sharp: str) -> None:
        try:
            core.make(address, where, sharp, news.put, lambda: state["stop"])
        except core.Stopped:
            news.put({"stage": "stopped"})
        except core.Failed as e:
            news.put({"stage": "failed", "why": str(e)})
        except Exception as e:                           # whatever else: said, not hidden
            news.put({"stage": "failed", "why": f"{type(e).__name__}: {e}"})

    def busy(on: bool) -> None:
        state["busy"] = on
        go.configure(text="取消" if on else "開始製作")
        for w in (entry, pick, *radios):
            w.configure(state="disabled" if on else "normal")

    def press() -> None:
        if state["busy"]:
            state["stop"] = True
            said.set("取消中…")
            return
        try:
            core.address(url.get())
        except core.Failed as e:
            said.set(str(e))
            return
        keep({"url": url.get().strip(), "folder": folder.get(), "size": size.get()})
        state["stop"] = False
        bar["value"] = 0
        said.set("開啟瀏覽器、載入回放…")
        busy(True)
        threading.Thread(target=work, args=(url.get(), folder.get(), size.get()), daemon=True).start()

    def hear() -> None:
        at = None
        while not news.empty():
            at = news.get()
        if at:
            stage = at["stage"]
            if stage == "film":
                part, took = at["part"], at["took"]
                bar["value"] = part * 1000
                left = f"，大約還要 {clock(took / part - took)}" if part > 0.03 else ""
                said.set(f"製作中 {part * 100:.0f}%（已經 {clock(took)}{left}）" + ("　這台電腦沒有用到顯示卡，會比較慢。" if at.get("soft") else ""))
            elif stage == "sound":
                bar["value"] = 1000
                said.set("畫面好了，混音、合成中…")
            elif stage == "done":
                busy(False)
                said.set(f"完成：{at['file']}（{at['size'] / 1048576:.0f} MB，花了 {clock(at['took'])}）")
            elif stage == "stopped":
                busy(False)
                bar["value"] = 0
                said.set("已取消。")
            elif stage == "failed":
                busy(False)
                said.set("沒有做成：" + at["why"])
        root.after(200, hear)

    go.configure(command=press)
    root.protocol("WM_DELETE_WINDOW", lambda: (state.update(stop=True), root.destroy()))
    hear()
    entry.focus_set()
    root.mainloop()
