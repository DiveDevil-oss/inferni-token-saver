"""Sums, dates and counting for Inferni AI: small models get these wrong when they do them in their head."""
from __future__ import annotations

import ast
import calendar
import math
import operator
import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

MOST_CHARS = 300
MOST_DIGITS = 60          # of a whole number: 9**9**9 would keep the PC busy for ever

_TWO = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
_CALLS = {"sqrt": math.sqrt, "round": round, "abs": abs, "min": min, "max": max, "floor": math.floor,
          "ceil": math.ceil}
_MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
_MONTHS |= {name.lower(): i for i, name in enumerate(calendar.month_abbr) if name} | {"sept": 9}
_DAYS = [name.lower() for name in calendar.day_name]
_FIXED = {"christmas": (12, 25), "christmas day": (12, 25), "christmas eve": (12, 24), "boxing day": (12, 26),
          "new year": (1, 1), "new year's day": (1, 1), "new years day": (1, 1), "new year's eve": (12, 31),
          "new years eve": (12, 31), "halloween": (10, 31), "valentine's day": (2, 14), "bonfire night": (11, 5)}


def work_out(sum_: str) -> str:
    """The exact answer to a sum such as "(12.50 * 3) + 20% of 80"."""
    text = sum_.strip().rstrip("=? ")
    if not text or len(text) > MOST_CHARS:
        raise ValueError("give one sum, such as (12.5 * 3) + 4")
    text = re.sub(r"[£€$]", "", text)
    if not re.search(r"[a-z]\(", text):     # 1,250 is one number, but max(1,250) has two
        text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    if re.search(r"[+-]\s*\d+(?:\.\d+)?\s*%\s*(?:$|[+)-])", text):
        raise ValueError("say what the % is of: 20% off 50 is 50 - 20% of 50")
    text = text.replace("×", "*").replace("÷", "/").replace("−", "-").replace("^", "**")
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*of\b", r"(\1/100)*", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%(?!\s*[\d(])", r"(\1/100)", text)
    try:
        found = _value(ast.parse(text.strip(), mode="eval").body)
    except (SyntaxError, RecursionError, TypeError) as e:
        raise ValueError("not a sum: use only numbers, + - * / % ** and brackets") from e
    except (ZeroDivisionError, OverflowError) as e:
        raise ValueError(str(e)) from e
    return f"{sum_.strip()} = {_number(found)}"


def _value(node: ast.AST) -> int | float:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _value(node.operand)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        left, right = _value(node.left), _value(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) * math.log10(abs(left) + 1) > MOST_DIGITS:
                raise ValueError("that number is too big")
            found = left ** right
        elif type(node.op) in _TWO:
            found = _TWO[type(node.op)](left, right)
        else:
            raise ValueError("that sign can't be used in a sum")
        if isinstance(found, complex):
            raise ValueError("there is no real answer")
        return found
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _CALLS
            and not node.keywords):
        return _CALLS[node.func.id](*(_value(a) for a in node.args))
    raise ValueError("not a sum: use only numbers, + - * / % ** and brackets")


def _number(value: int | float) -> str:
    if isinstance(value, float):
        value = float(f"{value:.12g}")   # 0.1 + 0.2 is 0.3
        if value.is_integer() and abs(value) < 1e15:
            value = int(value)
    return f"{value:,}"


def between(end: str, start: str = "", add: str = "", now: datetime | None = None) -> str:
    """How long it is from start (now, if empty) to end, or which day it is some time after start."""
    now = now or datetime.now()
    first, first_timed = _when(start or "today", now)
    if add.strip():
        last, timed = _later(first, add)
        timed = timed or first_timed
        return f"{add.strip()} from {_day(first, timed)} is {_day(last, timed)}."
    if not end.strip():
        return f"{_day(first, first_timed)}."
    last, last_timed = _when(end, now, after=first.date() if start else None)
    if first_timed or last_timed:
        if not start:
            first, first_timed = now, True
        if last < first and _only_time(end):
            last += timedelta(days=1)
        gap = last - first
        minutes = round(abs(gap).total_seconds() / 60)
        days, rest = divmod(minutes, 1440)
        length = ", ".join(_many(n, what) for n, what in ((days, "day"), (rest // 60, "hour"), (rest % 60, "minute"))
                           if n) or "no time"
        return f"From {_day(first, True)} to {_day(last, True)}: {length}{' ago' if gap < timedelta(0) else ''}."
    days = (last.date() - first.date()).days
    if not days:
        return f"{_day(last, False)}: the same day."
    weeks, left = divmod(abs(days), 7)
    more = " and ".join([_many(weeks, "week")] + ([_many(left, "day")] if left else []))
    more = f" ({more})" if weeks else ""
    return f"From {_day(first, False)} to {_day(last, False)}: {_many(abs(days), 'day')}{more}" \
           f"{', in the past' if days < 0 else ''}."


def age(born: str, time: str = "", zone: str = "", now: datetime | None = None) -> str:
    """How old someone or something is, to the second when the time is known, with the time zone of the place."""
    if not re.search(r"\b\d{4}\b", born):
        raise ValueError("the year is missing. Do not guess it: ask the owner which year")
    try:
        place = ZoneInfo(zone.strip()) if zone.strip() else None
    except (KeyError, OSError, ValueError) as e:
        raise ValueError(f"not a time zone: {zone}. Give it as Europe/Berlin") from e
    now = (now or datetime.now(UTC)).astimezone(place)
    start, timed = _when(f"{born} {time}".strip(), now.replace(tzinfo=None))
    # without a place it is this PC's own time zone
    start = start.replace(tzinfo=place) if place else start.astimezone()
    if start > now:
        raise ValueError(f"{_day(start, timed)} is still to come")
    birthdays = [_birthday(start.date(), y) for y in range(start.year, now.year + 1)]
    past = [d for d in birthdays if d <= now.date()]
    years, days = len(past) - 1, (now.date() - past[-1]).days
    said = (f"Born {_day(start, timed)}{f' ({zone.strip()} time)' if place and timed else ''}. "
            f"Age now: {_many(years, 'year')} and {_many(days, 'day')}. ")
    if not timed:
        return said + f"In days: {(now.date() - start.date()).days:,}."
    # in UTC, or a change to summer time would count as an hour of age
    seconds = int((now.astimezone(UTC) - start.astimezone(UTC)).total_seconds())
    whole, rest = divmod(seconds, 86400)
    hours, minutes, left = rest // 3600, rest // 60 % 60, rest % 60
    return said + (f"In days: {_many(whole, 'day')}, {_many(hours, 'hour')}, {_many(minutes, 'minute')} and "
                   f"{_many(left, 'second')}. As dd:HH:MM:SS: {whole}:{hours:02}:{minutes:02}:{left:02}.")


def _birthday(born: date, year: int) -> date:
    try:
        return born.replace(year=year)
    except ValueError:
        return date(year, 3, 1)     # 29 February


def _many(n: int, what: str) -> str:
    return f"{n:,} {what}{'' if n == 1 else 's'}"


def _day(when: datetime, timed: bool) -> str:
    return f"{when:%A} {when.day} {when:%B %Y}" + (f" {when:%H:%M}" if timed else "")


def _only_time(text: str) -> bool:
    return bool(re.fullmatch(r"\s*\d{1,2}(?::\d{2})?\s*(?:am|pm)?\s*", text.lower()))


def _when(text: str, now: datetime, after: date | None = None) -> tuple[datetime, bool]:
    """The moment that is meant, and whether a time of day was given. A day without a year is the next one."""
    said = " ".join(text.lower().replace(",", " ").split())
    hour = minute = 0
    clock = re.search(r"(?:\bat |[t ]|^)(\d{1,2}):(\d{2})(?::\d{2})?\s*(am|pm)?$"
                      r"|(?:\bat | |^)(\d{1,2})\s*(am|pm)$", said)
    if clock:
        hour, minute = int(clock[1] or clock[4]), int(clock[2] or 0)
        half = clock[3] or clock[5]
        if half:
            if not 1 <= hour <= 12:
                raise ValueError(f"not a time: {text}")
            hour = hour % 12 + (12 if half == "pm" else 0)
        said = said[:clock.start()].strip()
    if said == "now":
        return now, True
    day = _date(said, now.date(), after or now.date()) if said else now.date()
    return datetime(day.year, day.month, day.day, hour, minute), bool(clock)


def _date(said: str, today: date, after: date) -> date:
    said = re.sub(r"^(?:the|on) ", "", said)
    near = {"today": 0, "tomorrow": 1, "yesterday": -1}
    if said in near:
        return today + timedelta(days=near[said])
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", said):
        return date(int(m[1]), int(m[2]), int(m[3]))
    if m := re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", said):     # the UK way: day first
        return date(int(m[3]), int(m[2]), int(m[1]))
    weekday = re.sub(r"^(?:next|this) ", "", said)
    if weekday in _DAYS:
        return after + timedelta(days=(_DAYS.index(weekday) - after.weekday() - 1) % 7 + 1)
    said = re.sub(rf"^(?:{'|'.join(_DAYS)}) ", "", said)
    m = re.fullmatch(r"(.+?)(?: (\d{4}))?", said)
    name, year = m[1].replace("\u2019", "'"), int(m[2]) if m[2] else None
    if name in ("easter", "easter sunday", "good friday", "easter monday"):
        shift = {"good friday": -2, "easter monday": 1}.get(name, 0)
        return _next(lambda y: _easter(y) + timedelta(days=shift), year, after)
    if name in _FIXED:
        month, day = _FIXED[name]
    elif m := re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?(?: of)? ([a-z]+)", name):
        month, day = _MONTHS.get(m[2], 0), int(m[1])
    elif m := re.fullmatch(r"([a-z]+) (\d{1,2})(?:st|nd|rd|th)?", name):
        month, day = _MONTHS.get(m[1], 0), int(m[2])
    else:
        month = day = 0
    if not month:
        raise ValueError(f"not a date it knows: {said}. Give it as YYYY-MM-DD")
    if (month, day) == (2, 29) and year is None:
        year = next(y for y in range(after.year, after.year + 9)
                    if calendar.isleap(y) and date(y, 2, 29) >= after)
    return _next(lambda y: date(y, month, day), year, after)


def _next(make, year: int | None, after: date) -> date:
    if year is not None:
        return make(year)
    this = make(after.year)
    return this if this >= after else make(after.year + 1)


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    month, day = divmod(h + k - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _later(start: datetime, add: str) -> tuple[datetime, bool]:
    said = add.lower().replace(",", " ")
    parts = re.findall(r"([+-]?)\s*(\d+)\s*(minute|min|hour|day|week|month|year)s?\b", said)
    left = re.sub(r"([+-]?)\s*(\d+)\s*(minute|min|hour|day|week|month|year)s?\b|\band\b|\bago\b|\blater\b|\s", "", said)
    if not parts or left:
        raise ValueError("give the time to add as: 90 days, -2 weeks, 3 months, 5 hours")
    back = parts[0][0] == "-" or "ago" in said
    when, timed = start, False
    try:
        for _sign, number, what in parts:
            n = -int(number) if back else int(number)
            if what in ("month", "year"):
                months = when.year * 12 + when.month - 1 + n * (12 if what == "year" else 1)
                year, month = months // 12, months % 12 + 1
                when = when.replace(year=year, month=month, day=min(when.day, calendar.monthrange(year, month)[1]))
            else:
                timed = timed or what in ("min", "minute", "hour")
                when += timedelta(**{"minutes" if what == "min" else what + "s": n})
    except (OverflowError, ValueError, calendar.IllegalMonthError) as e:
        raise ValueError("that is too far away") from e
    return when, timed


def count(text: str, what: str = "") -> str:
    """How many words and letters a text has, and how often a letter or word is in it."""
    if not text:
        raise ValueError("give the text to count in")
    found = f"{_many(len(text.split()), 'word')}, {_many(len(text), 'character')}, " \
            f"{_many(sum(c.isalpha() for c in text), 'letter')}."
    if what:
        times = text.lower().count(what.lower())
        found = f"\"{what}\" is in it {_many(times, 'time')} (capitals or not). In all: {found}"
    return found
