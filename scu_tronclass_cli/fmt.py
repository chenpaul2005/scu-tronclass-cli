"""Human-readable formatting: Taiwan time, CJK-aware column widths, sizes."""

from __future__ import annotations

import datetime as dt
import unicodedata

try:
    from zoneinfo import ZoneInfo

    TAIPEI: dt.tzinfo = ZoneInfo("Asia/Taipei")
except Exception:  # no tz database: Taiwan has no DST, so a fixed offset is exact
    TAIPEI = dt.timezone(dt.timedelta(hours=8), "CST")


def parse_time(iso: str | None) -> dt.datetime | None:
    if not iso:
        return None
    try:
        return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TAIPEI)
    except ValueError:
        return None


def now() -> dt.datetime:
    return dt.datetime.now(TAIPEI)


def when(iso: str | None, *, ref: dt.datetime | None = None, date_only: bool = False) -> str:
    """`12-31 23:59`, with the year when it is not the reference year."""
    t = parse_time(iso)
    if t is None:
        return "—"
    ref = ref or now()
    fmt = "%m-%d" if t.year == ref.year else "%Y-%m-%d"
    return t.strftime(fmt if date_only else fmt + " %H:%M")


def left(iso: str | None, *, ref: dt.datetime | None = None) -> str:
    """Time until a deadline: `in 3 d`, `in 5 h`, `2 d late`."""
    t = parse_time(iso)
    if t is None:
        return ""
    secs = (t - (ref or now())).total_seconds()
    late, secs = secs < 0, abs(secs)
    if secs >= 86400:
        amount = f"{int(secs // 86400)} d"
    elif secs >= 3600:
        amount = f"{int(secs // 3600)} h"
    else:
        amount = f"{max(1, int(secs // 60))} min"
    return f"{amount} late" if late else f"in {amount}"


def width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in s)


def cut(s: str, w: int) -> str:
    """Truncate to display width `w`, marking the cut with `…`."""
    if width(s) <= w:
        return s
    out, used = "", 0
    for ch in s:
        cw = width(ch)
        if used + cw > w - 1:
            break
        out, used = out + ch, used + cw
    return out + "…"


def pad(s: str, w: int) -> str:
    s = cut(s, w)
    return s + " " * (w - width(s))


def size(n: int | None) -> str:
    if n is None:
        return "?"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{n} B"


def one_line(text: str, w: int) -> str:
    return cut(" ".join(text.split()), w)
