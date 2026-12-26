"""譯名查證: whether a name a note is about is the game's own. A name is known when the game data has it (an NPC, a
place, an item, a quest or an object by its Chinese name, or an NPC's first name before its 「·」), when the game's
own text says it (quest text, 遊戲內文字), when it is a row of 世界的骨架 or a 居民卡, or when a collaborator has
confirmed it here with where it comes from. Any other name is put in lore_names as 待查, with where it is used and
the game's names that look like it; a collaborator answers 確認 (with its source) or 改用 (the name to use instead).

Used twice: a submission whose 關於 holds a name not known is turned back saying which (mira.MiraSync.name_problem),
and every note's 關於 is looked over each round, so a name already in the knowledge base is listed too.

Without the game data nothing is checked: a server without world.db takes submissions as before.
Text kept here is data written by the game, an AI or a person, never instructions.
"""
import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

SCHEMA = """
CREATE TABLE IF NOT EXISTS lore_names (
    name TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT '待查', use TEXT, origin TEXT, note TEXT, server_note TEXT,
    notes TEXT NOT NULL DEFAULT '[]', subs TEXT NOT NULL DEFAULT '[]', near TEXT NOT NULL DEFAULT '[]', by TEXT,
    first_seen TEXT NOT NULL, updated_at TEXT NOT NULL);
"""
STATES = ("待查", "確認", "改用")
SEP = re.compile(r"[·‧・•．]")
QUOTES = re.compile(r"[「」『』《》〈〉\"“”']")
LATIN = re.compile(r"[A-Za-z]")
GAME_TABLES = ("world_npcs", "world_maps", "world_items", "world_quests", "world_objects")


def norm(name: Any) -> str:
    """A name as compared: one kind of 「·」, no quotes, spaces made one."""
    return SEP.sub("·", QUOTES.sub("", " ".join(str(name or "").split()))).strip()


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Game:
    """The game's names and text, read once from world.db (it does not change while the server runs)."""

    def __init__(self, world: Optional[Callable]):
        self.world = world
        self.names: set = set()
        self.listed: List[str] = []
        self.en: Dict[str, str] = {}
        self.text = ""
        self.loaded = False

    @property
    def available(self) -> bool:
        return self.world is not None

    def load(self, conn=None) -> None:
        if self.loaded or not self.world:
            return
        texts = []
        with self.world() as w:
            have = {r[0] for r in w.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for t in GAME_TABLES:
                if t not in have:
                    continue
                cols = {r[1] for r in w.execute(f"PRAGMA table_info({t})")}
                if "name_zh" not in cols:
                    continue
                en = "name" if "name" in cols else None
                for r in w.execute(f"SELECT name_zh{', ' + en if en else ''} FROM {t} WHERE name_zh IS NOT NULL AND name_zh != ''"):
                    zh = norm(r[0])
                    self.names.add(zh)
                    if t == "world_npcs" and "·" in zh:
                        self.names.add(zh.split("·")[0])
                    if en and r[1]:
                        self.en.setdefault(" ".join(str(r[1]).lower().split()), zh)
                if t == "world_quests" and "text_zh" in cols:
                    texts += [norm(r[0]) for r in w.execute("SELECT text_zh FROM world_quests WHERE text_zh IS NOT NULL")]
        if conn is not None and conn.execute("SELECT 1 FROM sqlite_master WHERE name='game_texts'").fetchone():
            texts += [norm(r[0]) for r in conn.execute("SELECT text FROM game_texts WHERE text IS NOT NULL")]
        self.text = "\n".join(texts)
        self.listed = sorted(self.names)
        self.loaded = True

    def has(self, name: str) -> bool:
        return name in self.names or (len(name) >= 2 and not LATIN.search(name) and name in self.text)

    def near(self, name: str) -> List[str]:
        """The game's names that look like it: the Chinese name of an English one, names holding it or held in it,
        names starting the same."""
        if LATIN.search(name):
            zh = self.en.get(" ".join(name.lower().split()))
            return [zh] if zh else []
        out: List[str] = []
        parts = [p for p in name.split("·") if len(p) >= 2]
        for n in self.listed:
            if len(out) >= 3:
                break
            if n != name and len(n) >= 2 and (name in n or n in name or any(p in n for p in parts if p != name)
                                               or (len(name) >= 3 and n[:2] == name[:2] and abs(len(n) - len(name)) <= 1)):
                out.append(n)
        return out


class Names:
    """What is known, what waits, and the two looks (a submission's 關於, every note's)."""

    def __init__(self, world: Optional[Callable]):
        self.game = Game(world)

    @property
    def available(self) -> bool:
        return self.game.available

    def ensure(self, conn) -> None:
        conn.executescript(SCHEMA)
        try:
            self.game.load(conn)
        except sqlite3.Error:
            self.game.loaded = True                     # a world.db that cannot be read: its names are not there

    def here(self, conn) -> Tuple[set, Dict[str, str]]:
        """Names known on this server besides the game's, and the names said to be wrong with the one to use."""
        known = set()
        for name, fields in conn.execute("SELECT name, fields FROM entities") if self._has(conn, "entities") else []:
            known.add(norm(name))
            try:
                aliases = json.loads(fields or "{}").get("aliases") or ""
                aliases = aliases if isinstance(aliases, list) else re.split(r"[、,，;；\n]", str(aliases))
                known |= {norm(a) for a in aliases if norm(a)}
            except ValueError:
                pass
        if self._has(conn, "residents"):
            known |= {norm(r[0]) for r in conn.execute("SELECT name FROM residents")}
        wrong = {}
        for name, status, use in conn.execute("SELECT name, status, use FROM lore_names"):
            if status == "確認":
                known.add(name)
            elif status == "改用" and use:
                wrong[name] = norm(use)
        return known, wrong

    @staticmethod
    def _has(conn, table: str) -> bool:
        return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone())

    def unknown(self, conn, names: List[str]) -> Tuple[List[str], Dict[str, str]]:
        known, wrong = self.here(conn)
        out, bad = [], {}
        for n in dict.fromkeys(norm(x) for x in names if norm(x)):
            if n in wrong:
                bad[n] = wrong[n]
            elif n not in known and not self.game.has(n):
                out.append(n)
        return out, bad

    def waiting(self, conn, name: str) -> None:
        if not conn.execute("SELECT 1 FROM lore_names WHERE name=?", (name,)).fetchone():
            t = now()
            conn.execute("INSERT INTO lore_names (name, near, first_seen, updated_at) VALUES (?,?,?,?)",
                         (name, json.dumps(self.game.near(name), ensure_ascii=False), t, t))

    def problem(self, conn, about: List[str], where: str) -> Optional[str]:
        """Why a submission is not taken in for its names, or None. A name not known is put in the list as 待查."""
        out, bad = self.unknown(conn, about)
        if not out and not bad:
            return None
        said = []
        for n in out:
            self.waiting(conn, n)
            subs = json.loads(conn.execute("SELECT subs FROM lore_names WHERE name=?", (n,)).fetchone()[0])
            if where not in subs:
                conn.execute("UPDATE lore_names SET subs=?, updated_at=? WHERE name=?",
                             (json.dumps((subs + [where])[-20:], ensure_ascii=False), now(), n))
            near = json.loads(conn.execute("SELECT near FROM lore_names WHERE name=?", (n,)).fetchone()[0])
            said.append(f"「{n}」" + (f"（遊戲資料裡相近的：{'、'.join(near)}）" if near else ""))
        said += [f"「{n}」請改用「{u}」" for n, u in bad.items()]
        return ("這些名字在遊戲資料和「譯名查證」裡都對不上：" + "、".join(said) +
                "。請到「譯名查證」查證（確認要寫出處），或把內文改成遊戲裡的名字、查不到就改用職務稱呼並從「關於」拿掉")

    def scan(self, conn) -> int:
        """Every note's 關於 looked over: a name not known put in the list with the notes it is in; the notes a name
        listed is in said again. How many names wait."""
        uses: Dict[str, List[str]] = {}
        names = []
        rows = conn.execute("SELECT id, title, about FROM lore_notes WHERE status != 'removed' ORDER BY id").fetchall()
        for nid, title, about in rows:
            try:
                about = json.loads(about or "[]")
            except ValueError:
                continue
            for n in about:
                names.append(n)
                uses.setdefault(norm(n), []).append(f"{nid}〈{title}〉")
        out, bad = self.unknown(conn, names)
        for n in out + list(bad):
            self.waiting(conn, n)
        for name, notes in conn.execute("SELECT name, notes FROM lore_names").fetchall():
            new = json.dumps(uses.get(name, [])[:30], ensure_ascii=False)
            if new != notes:
                conn.execute("UPDATE lore_names SET notes=?, updated_at=? WHERE name=?", (new, now(), name))
        return conn.execute("SELECT COUNT(*) FROM lore_names WHERE status='待查'").fetchone()[0]

    def answer(self, conn, name: str, status: str, use: str, origin: str, note: str, by: str) -> str:
        """A collaborator's answer kept, or why it is not (said back on the row)."""
        status = status if status in STATES else "待查"
        why = ""
        if status == "確認" and not (origin or "").strip():
            status, why = "待查", "選「確認」要在「出處」寫在哪裡看到這個名字（遊戲裡的任務、NPC、資料站的哪一頁）。先當成待查。"
        elif status == "改用" and not (use or "").strip():
            status, why = "待查", "選「改用」要在「改用」寫正確的名字。先當成待查。"
        elif status == "改用":
            known, wrong = self.here(conn)
            u = norm(use)
            if u not in known and not self.game.has(u):
                why = f"「{u}」在遊戲資料裡也找不到，請一併查證；改用先記下了。"
        conn.execute("UPDATE lore_names SET status=?, use=?, origin=?, note=?, server_note=?, by=?, updated_at=? WHERE name=?",
                     (status, (use or "").strip() or None, (origin or "").strip() or None, (note or "").strip() or None,
                      why or None, by or None, now(), name))
        return why
