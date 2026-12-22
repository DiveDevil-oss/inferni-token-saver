"""The model comparison's hard tasks can be solved: known-good answers pass its checks and wrong ones don't."""

import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "compare_models", Path(__file__).parents[1] / "evals" / "compare_models.py")
compare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compare)

CRON = '''
from datetime import datetime, timedelta
def field(text, low, high):
    out = set()
    for part in text.split(","):
        part, _, step = part.partition("/")
        if part == "*": a, b = low, high
        elif "-" in part: a, b = map(int, part.split("-"))
        else: a = int(part); b = high if step else a
        out |= set(range(a, b + 1, int(step or 1)))
    return out
def next_run(cron, after):
    m, h, d, mo, w = cron.split()
    mins, hours, days, months = field(m, 0, 59), field(h, 0, 23), field(d, 1, 31), field(mo, 1, 12)
    week = {x % 7 for x in field(w, 0, 7)}
    day = after.replace(hour=0, minute=0, second=0, microsecond=0)
    for i in range(366 * 5 + 1):
        now = day + timedelta(days=i)
        in_day, in_week = now.day in days, now.isoweekday() % 7 in week
        good = (in_day or in_week) if d != "*" and w != "*" else (in_day and in_week)
        if now.month in months and good:
            for a in sorted(hours):
                for b in sorted(mins):
                    if now.replace(hour=a, minute=b) > after:
                        return now.replace(hour=a, minute=b)
    return None
'''

CALC = '''
import re
def calc(text):
    parts, at = [], 0
    text = text.strip()
    while at < len(text):
        m = re.compile(r"\\s*(\\d+\\.?\\d*|\\.\\d+|\\*\\*|[-+*/()])").match(text, at)
        if not m: raise ValueError(text)
        parts.append(m[1]); at = m.end()
    parts.append(None)
    def take(): return parts.pop(0)
    def add():
        v = mul()
        while parts[0] in ("+", "-"): v = v + mul() if take() == "+" else v - mul()
        return v
    def mul():
        v = unary()
        while parts[0] in ("*", "/"): v = v * unary() if take() == "*" else v / unary()
        return v
    def unary():
        if parts[0] == "-": take(); return -unary()
        return power()
    def power():
        v = atom()
        if parts[0] == "**": take(); return v ** unary()
        return v
    def atom():
        p = take()
        if p == "(":
            v = add()
            if take() != ")": raise ValueError(text)
            return v
        if p is None or p in "+-*/**)": raise ValueError(text)
        return float(p)
    v = add()
    if parts != [None]: raise ValueError(text)
    return v
'''

DIFF = '''
def diff_lines(old, new):
    n, m = len(old), len(new)
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        row, under = best[i], best[i + 1]
        for j in range(m - 1, -1, -1):
            row[j] = under[j + 1] + 1 if old[i] == new[j] else max(under[j], row[j + 1])
    out, i, j = [], 0, 0
    while i < n or j < m:
        if i < n and j < m and old[i] == new[j]: out.append((" ", old[i])); i += 1; j += 1
        elif i < n and (j == m or best[i + 1][j] >= best[i][j + 1]): out.append(("-", old[i])); i += 1
        else: out.append(("+", new[j])); j += 1
    return out
'''

CACHE = '''
import asyncio
class Cache:
    def __init__(self, load, ttl, clock):
        self.load, self.ttl, self.clock = load, ttl, clock
        self.data, self.busy = {}, {}
    async def get(self, key):
        if key in self.data and self.data[key][0] > self.clock():
            return self.data[key][1]
        if key not in self.busy:
            self.busy[key] = asyncio.ensure_future(self._fill(key))
        return await self.busy[key]
    async def _fill(self, key):
        try:
            value = await self.load(key)
            self.data[key] = (self.clock() + self.ttl, value)
            return value
        finally:
            del self.busy[key]
'''


@pytest.mark.parametrize("answer, task", list(zip([CRON, CALC, DIFF, CACHE], compare.HARD_CODE, strict=True)),
                         ids=["cron", "calc", "diff", "cache"])
def test_hard_tasks_are_fair(answer, task):
    assert compare.runs(f"Here it is:\n```python\n{answer}\n```", task[1])
    assert not compare.runs("```python\npass\n```", task[1])
