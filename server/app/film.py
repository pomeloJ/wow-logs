"""影片時間: where the moments of a session fall in its replay, and what can be said there.

The replay tells hours in minutes, and not evenly: a fight is slowed, the road between two fights is
gone in a second. Two things minutes apart may be a second apart on the screen, so a line written for
each of them cannot be said before the next is due, and the replay stands still while the voice
catches up. Only the replay's own code (replay.js) knows where a moment falls, so the back office's
page asks it and sends the answer here: `points`, pairs of a moment (ms) and its second of the film.

With that, the writing is given room instead of a guess: the moments worth a line that fall together
are told in one line (`slots`), each line is told how many characters it has, a stretch is given only
the asides its silence holds (`quiet`), and what the replay would leave out for want of room is not
kept, nor spoken (`fit`, the replay's own placing of asides, `spread`, done here as it does it).
"""

from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

CPS = 4.8          # characters a second, as the voices in use say them (measured: 4.7 to 4.9)
BREATH = 0.6       # seconds between two lines
SHORT = 5.0        # moments nearer than this on the film are one line's worth
ASIDE = 10.5       # seconds an aside takes, with its breath
MOST, LEAST = 55, 14


def need(text: str) -> float:
    """Seconds the replay counts for a line when it places the asides (replay.js, spread)."""
    return 1 + len(text) / 5.2


def room_for(seconds: float) -> int:
    """How many characters can be said in so many seconds of film."""
    return max(LEAST, min(MOST, int((seconds - BREATH) * CPS)))


def tight(text: str, seconds: float) -> bool:
    """Whether a line is clearly longer than the seconds of film it has (a little over is made up for
    by the replay, which slows for a line still being said)."""
    return len(text) > room_for(seconds) * 1.15 + 2


def _when(v: Any) -> datetime:
    d = v if isinstance(v, datetime) else datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _z(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


class Film:
    """A session's moments on its film: `at` a moment's second, `real` the moment of a second."""

    def __init__(self, points: List[Tuple[float, float]], total: Optional[float] = None):
        pts, top = [], 0.0
        for ms, sec in sorted((float(a), float(b)) for a, b in points):
            top = max(top, sec)                      # the film never runs backwards
            if pts and pts[-1][0] == ms:
                pts[-1] = (ms, top)
            else:
                pts.append((ms, top))
        if len(pts) < 2:
            raise ValueError("a film needs two points at least")
        self.ms, self.sec = [p[0] for p in pts], [p[1] for p in pts]
        self.total = max(float(total or 0), self.sec[-1])

    def at(self, t: Any) -> float:
        ms = _when(t).timestamp() * 1000
        i = bisect_right(self.ms, ms)
        if i == 0:
            return self.sec[0]
        if i == len(self.ms):
            return self.sec[-1]
        a, b = self.ms[i - 1], self.ms[i]
        return self.sec[i - 1] + (self.sec[i] - self.sec[i - 1]) * (ms - a) / (b - a)

    def real(self, sec: float) -> datetime:
        i = bisect_right(self.sec, sec)
        if i == 0:
            ms = self.ms[0]
        elif i == len(self.sec):
            ms = self.ms[-1]
        else:
            a, b = self.sec[i - 1], self.sec[i]
            ms = self.ms[i - 1] + (self.ms[i] - self.ms[i - 1]) * (sec - a) / (b - a)
        return datetime.fromtimestamp(ms / 1000, timezone.utc)

    def points(self) -> List[List[float]]:
        return [[int(a), round(b, 2)] for a, b in zip(self.ms, self.sec)]


def spread(lines: List[Dict[str, Any]], film: Film) -> List[Dict[str, Any]]:
    """The lines as the replay tells them, in its order: each {i (its place in `lines`), r, room, aside}.
    An aside is moved into the silence between the lines around it; the ones a silence has no room for
    are not in the answer. `room`: the seconds a line has before the replay would wait for it."""
    items = sorted(({"i": i, "aside": bool(x.get("aside")), "r": film.at(x["t"]), "by": film.at(x["by"]) if x.get("by") else None,
                     "need": need(x["text"])} for i, x in enumerate(lines)), key=lambda x: x["r"])
    out: List[Dict[str, Any]] = []
    i = 0
    while i < len(items):
        if not items[i]["aside"]:
            out.append(items[i])
            i += 1
            continue
        j = i
        while j < len(items) and items[j]["aside"]:
            j += 1
        prev, run = (out[-1] if out else None), items[i:j]
        a = max(prev["r"] + prev["need"], prev["by"] or 0) if prev else 0.5
        b = (items[j]["r"] if j < len(items) else film.total) - 0.5
        total = sum(x["need"] for x in run)
        while run and total > b - a + 2:
            total -= run.pop()["need"]
        slack, at = max(0.0, b - a - total) / (len(run) + 1), a
        for x in run:
            at += slack
            x["r"], x["by"] = at, None
            at += x["need"]
            out.append(x)
        i = j
    for k, x in enumerate(out):
        nxt = out[k + 1]["r"] - 0.4 if k + 1 < len(out) else film.total
        x["room"] = max(x["r"] + 1, min(x["by"] if x["by"] is not None else float("inf"), nxt)) - x["r"]
    return out


def settle(lines: List[Dict[str, Any]], film: Film, even: float = 12.0) -> List[Dict[str, Any]]:
    """The lines with every aside in a silence of the film that has room for it, the asides evened out over
    the silences. A writer knows what to say in a stretch, not where the film is quiet: left as written,
    the asides of a stretch crowd one silence and are left out while the next is empty. So one written
    into a silence already full goes to the nearest that has room, and while some silence would leave
    more than `even` seconds without a word between its lines, it takes an aside from the nearest silence
    that can spare one. An aside that is moved keeps its place among the others; its `t` becomes a moment
    of its new silence. And a line whose `by` comes on the film before the line can be said loses it: the
    replay would stand still there. In order of their moments."""
    lines = [{k: v for k, v in x.items() if k != "by" or film.at(v) - film.at(x["t"]) >= need(x["text"])} for x in lines]
    order = sorted(range(len(lines)), key=lambda i: film.at(lines[i]["t"]))
    events = [i for i in order if not lines[i].get("aside")]
    marks = [film.at(lines[i]["t"]) for i in events]
    span = []                                        # the silence before each event line, and the one after the last
    for g in range(len(events) + 1):
        prev = lines[events[g - 1]] if g else None
        a = max(marks[g - 1] + need(prev["text"]), film.at(prev["by"]) if prev.get("by") else 0) if prev else 0.5
        span.append((a, (marks[g] if g < len(events) else film.total) - 0.5))
    room = [b - a + 2 for a, b in span]
    held: List[List[int]] = [[] for _ in span]
    used = [0.0] * len(span)
    say = lambda i: need(lines[i]["text"])                                                     # noqa: E731
    for i in order:
        if lines[i].get("aside"):
            own = sum(1 for m in marks if m <= film.at(lines[i]["t"]))
            g = next((g for g in sorted(range(len(span)), key=lambda g: (abs(g - own), g < own)) if used[g] + say(i) <= room[g]), None)
            held[own if g is None else g].append(i)  # no room anywhere: where it was written, to be left out
            if g is not None:
                used[g] += say(i)
    still = lambda g: (room[g] - 2 - used[g]) / (len(held[g]) + 1)                             # noqa: E731
    for _ in range(80):
        g = max(range(len(span)), key=still)
        if still(g) <= even:
            break
        for d in sorted((d for d in range(len(span)) if d != g and held[d]), key=lambda d: abs(d - g)):
            i = held[d][0] if d > g else held[d][-1]
            if used[g] + say(i) <= room[g] and (room[d] - 2 - used[d] + say(i)) / len(held[d]) < still(g):
                held[d].remove(i)
                held[g].insert(len(held[g]) if d > g else 0, i)
                used[d], used[g] = used[d] - say(i), used[g] + say(i)
                break
        else:
            break
    out: List[Dict[str, Any]] = []
    for g, (a, b) in enumerate(span):
        lo = _when(lines[events[g - 1]]["t"]) if g else None
        hi = _when(lines[events[g]]["t"]) if g < len(events) else None
        for k, i in enumerate(held[g]):
            t = film.real(a + (k + 1) * max(0.0, b - a) / (len(held[g]) + 1))
            if hi is not None:
                t = min(t, hi - timedelta(seconds=1))
            if lo is not None:
                t = max(t, lo)
            if out:
                t = max(t, _when(out[-1]["t"]))
            out.append({**lines[i], "t": _z(t)})
        if g < len(events):
            out.append(dict(lines[events[g]]))
    return out


def fit(lines: List[Dict[str, Any]], film: Film) -> Dict[str, Any]:
    """The lines the replay has room to tell (the asides it would leave out are gone), `cut` how many
    went, and `tight`: the lines longer than their room, as (place in the lines kept, characters there
    is room for, seconds of room)."""
    told = spread(lines, film)
    keep = sorted(x["i"] for x in told)
    place = {i: n for n, i in enumerate(keep)}
    over = sorted((place[x["i"]], room_for(x["room"]), round(x["room"], 1)) for x in told
                  if not x["aside"] and tight(lines[x["i"]]["text"], x["room"]))
    return {"lines": [lines[i] for i in keep], "cut": len(lines) - len(keep), "tight": over}


def silences(lines: List[Dict[str, Any]], film: Film, least: float = 30.0) -> List[Tuple[float, float]]:
    """The stretches of film (from, to) longer than `least` seconds in which nothing is said."""
    told, out, at = spread(lines, film), [], 0.0
    for x in told + [{"r": film.total, "need": 0}]:
        if x["r"] - at > least:
            out.append((at, x["r"]))
        at = max(at, x["r"] + x["need"])
    return out


def slots(events: List[Dict[str, Any]], film: Film) -> List[Dict[str, Any]]:
    """The moments a plan would give a line each, as lines there is room for: the ones that fall within
    a few seconds of film are told together (in one line, or in two or three one after the other when
    the film is quiet afterwards), and each is given `chars`, the characters it can be said in."""
    ev = sorted(({**e, "_r": film.at(e["t"])} for e in events), key=lambda e: e["_r"])
    groups: List[List[Dict[str, Any]]] = []
    for e in ev:
        if groups and e["_r"] - groups[-1][0]["_r"] < SHORT:
            groups[-1].append(e)
        else:
            groups.append([e])
    out = []
    for n, g in enumerate(groups):
        r0 = g[0]["_r"]
        room = (groups[n + 1][0]["_r"] if n + 1 < len(groups) else film.total) - 0.4 - r0
        pieces = max(1, min(len(g), 3, int(room // 9)))
        step = min(room / pieces, 11.0) if pieces > 1 else room
        for k in range(pieces):
            part = g[k * len(g) // pieces:(k + 1) * len(g) // pieces]
            item = {"t": part[0]["t"] if k == 0 else _z(max(film.real(r0 + k * step), _when(part[0]["t"]))),
                    "what": "；".join(e["what"] for e in part)[:400]}
            have = step
            ends = [film.at(e["by"]) for e in part if e.get("by")]
            if pieces == 1 and ends and min(max(ends), r0 + room) - r0 >= 6:      # a fight long enough on the film to be told within
                item["by"] = max((e["by"] for e in part if e.get("by")), key=film.at)
                have = min(max(ends), r0 + room) - r0
            item["chars"] = room_for(have)
            out.append(item)
    return out


def quiet(items: List[Dict[str, Any]], film: Film) -> List[datetime]:
    """Where asides fit between the lines of `slots`: the moment of each one there is room for."""
    marks = [(0.0, 0.0)] + [(film.at(x["t"]), x["chars"] / CPS + BREATH) for x in items] + [(film.total, 0.0)]
    out = []
    for (a, took), (b, _) in zip(marks, marks[1:]):
        lo, n = a + took, int(max(0.0, b - a - took - 1) // ASIDE)
        out += [film.real(lo + (k + 0.5) * (b - lo) / n) for k in range(n)]
    return out


def filmed(f: Dict[str, Any], film: Optional[Film]) -> Dict[str, Any]:
    """The facts of a session (narration.facts) with its film: the timeline then says where on the film
    each thing falls, and the head how much can be said in all."""
    if film is None:
        return f
    most = int(film.total * 0.85 / ASIDE)
    f["film"] = film
    f["asides"] = max(2, most // 2)
    f["head"] = [x for x in f["head"] if not x.startswith("這一場大約要")]
    f["note"] = [
        "## 影片時間（談句數和每句多長時，以這一節為準）",
        f"回放把這一場 {round((f['end'] - f['start']).total_seconds() / 60)} 分鐘壓成 {round(film.total)} 秒的影片，趕路和空檔壓得最多："
        "真實時間隔好幾分鐘的兩件事，在影片裡可能只隔一兩秒。時間軸每一行都標了那件事在影片的第幾秒。",
        f"旁白一秒大約講 {CPS:g} 個字，整部影片講得完的大約是 {most} 句（事件句和閒聊句合計），多寫的播不到。",
        "- 一句事件句從它的影片時刻開始講，要在下一句事件句的影片時刻之前講完：隔 5 秒最多 20 個字，隔 8 秒最多 35 個字，"
        f"隔 12 秒以上最多 {MOST} 個字。",
        "- 在影片裡相隔不到 5 秒的幾件事，併成一句講，或只挑最重要的一件講；不要一件一句。",
        "- 閒聊句只放在影片裡真的有空的地方：前後兩句事件句在影片裡隔 20 秒以上，中間才放得下一句閒聊句，每多 10 秒多一句。"
        "放不下的不要寫。",
        "- 影片的秒數是給你排句子用的，觀眾不知道有影片時間：台詞裡不要講影片幾秒、壓成幾秒；這一場多長就講真實的分鐘數。",
        ""]
    return f
