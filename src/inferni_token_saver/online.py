"""What Inferni AI's chat may look at outside the projects: the web, and the owner's own status page.

Only for the chat (never for ask_ai), and each part only when it is switched on in the config. The model reads private
notes and strangers' web pages in one talk, so a page must not be able to make it send those notes away: it can open
only addresses that a web search gave or that the owner typed, and secrets are taken out of what it searches for.
"""
from __future__ import annotations

import re

import httpx

MOST_RESULTS = 6
ENGINES = ("bing", "yahoo", "auto")   # tried in this order; the others often refuse a program
ADVERT = re.compile(r"https?://(?:www\.)?(?:bing\.com/aclick|duckduckgo\.com/y\.js|google\.\w+/aclk)")
PART_CHARS = 7000
SHORT = 30          # a state is a word or two; longer is a note about it


class OnlineError(ValueError):
    pass


def plain(url: str) -> str:
    """One way to write an address, to compare it with the allowed ones."""
    return url.strip().split("#", 1)[0].rstrip("/.,;:!?)>]\"'")


def addresses(text: str) -> set[str]:
    return {plain(u) for u in re.findall(r"https?://[^\s<>\"]+", text)}


def search_web(question: str, region: str) -> list[dict[str, str]]:
    """The first results: title, url and text."""
    try:
        from ddgs import DDGS
    except ImportError as e:
        raise OnlineError('web search needs the "search" extra: pip install "inferni-token-saver[search]"') from e
    for engine in ENGINES:
        try:
            found = DDGS(timeout=8).text(question, region=region, max_results=MOST_RESULTS + 3, backend=engine)
        except Exception:  # noqa: BLE001, S112 - its own errors, also for "no results": the next engine may work
            continue
        good = [{"title": str(r.get("title", ""))[:150], "url": str(r["href"]), "text": str(r.get("body", ""))[:500]}
                for r in found if str(r.get("href", "")).startswith(("http://", "https://"))
                and not ADVERT.match(str(r["href"]))]
        if good:
            return good[:MOST_RESULTS]
    raise OnlineError("the web search gave nothing. Try other words")


def read_status(url: str, client: httpx.Client) -> str:
    """The status page (JSON) as short lines."""
    try:
        answer = client.get(url, timeout=15)
        answer.raise_for_status()
        data = answer.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OnlineError(f"the status page is not answering ({type(e).__name__})") from e
    return status_lines(data) or "The status page shows nothing."


def status_lines(data: object, title: str = "") -> str:
    """Every list of named things with a state, wherever it is in the JSON, one line for each thing."""
    if isinstance(data, dict):
        own = ", ".join(f"{k}: {_word(v)}" for k, v in data.items() if isinstance(v, bool)) if title else ""
        parts = [f"{title}: {own}"] if own else []
        parts += [status_lines(v, k) for k, v in data.items() if isinstance(v, (dict, list))]
        return "\n".join(p for p in parts if p)
    if not isinstance(data, list):
        return ""
    lines = [line for item in data if (line := _line(item))]
    return f"{title}:\n" + "\n".join(lines) if lines else ""


def _word(value: object) -> str:
    return {True: "yes", False: "no"}.get(value, str(value)) if isinstance(value, bool) else str(value)


def _line(item: object) -> str:
    if not isinstance(item, dict) or not item.get("name"):
        return ""
    states = [item[k] for k in ("state", "up", "online", "level") if k in item]
    if not states or not isinstance(states[0], (str, bool)) or len(str(states[0])) > SHORT:
        return ""
    more = [f"{k}: {_word(v)}" for k, v in item.items()
            if k not in ("name", "url", "icon", "page") and isinstance(v, (str, int, float))
            and not (isinstance(v, (int, float)) and v > 1e9) and v != "" and len(str(v)) <= 120]
    return f"- {item['name']}: " + ", ".join(more)
