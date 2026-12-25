"""Browser screenshots at a lower cost: part of the PostToolUse hook.

- The same picture as the last one in this chat becomes one line of text: nothing changed on the page.
- A full-size screenshot (no ``scale`` asked for) is made smaller, with a note on how to turn its pixels into click
  coordinates. A zoom is never made smaller.

A call that sets ``scale`` itself always gets its picture exactly as it came.

The browser also repeats its list of tabs after every action. A list that has not changed becomes one short line.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
from pathlib import Path

from .extract import image_size, image_tokens
from .squash import _image_data

NOTE_TOKENS = 45
TABS = "Tab Context:"
SAME_TABS = "Tab Context: unchanged."


def _pictures_asked(tool: str, args: dict) -> list[dict]:
    """The inputs of the calls that give a picture, in order."""
    name = tool.rsplit("__", 1)[-1]
    if name == "computer":
        calls = [args]
    elif name == "browser_batch":
        calls = [a.get("input") for a in args.get("actions") or []
                 if isinstance(a, dict) and str(a.get("name") or "").rsplit("__", 1)[-1] == "computer"]
    else:
        return []
    return [c for c in calls if isinstance(c, dict) and c.get("action") in ("screenshot", "zoom")]


def _smaller(raw: bytes, width: int) -> bytes | None:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as im:
            kind = im.format
            if kind not in ("PNG", "JPEG", "WEBP"):
                return None
            if im.mode not in ("RGB", "RGBA", "L"):
                im = im.convert("RGB")
            small = im.resize((width, max(1, round(im.height * width / im.width))), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            small.save(out, kind, **({} if kind == "PNG" else {"quality": 85}))
        return out.getvalue()
    except Exception:  # noqa: BLE001 - no Pillow, or a picture it can't read: leave it as it is
        return None


def _with_data(block: dict, raw: bytes) -> dict:
    data = base64.b64encode(raw).decode()
    if isinstance(block.get("source"), dict):
        return dict(block, source=dict(block["source"], data=data))
    return dict(block, data=data)


def state_file(data_dir: Path, hook_input: dict) -> Path:
    """One per chat, and per subagent: what a subagent saw is not in the main chat."""
    who = f"{hook_input.get('session_id') or 'unknown'}-{hook_input.get('agent_id') or 'main'}"
    return data_dir / "squash" / f"screen-{re.sub(r'[^A-Za-z0-9_-]', '_', who)[:120]}.json"


def _tabs_file(data_dir: Path, hook_input: dict) -> Path:
    file = state_file(data_dir, hook_input)
    return file.with_name("tabs-" + file.name)


def trim_tabs(hook_input: dict, data_dir: Path) -> tuple[list | None, int]:
    """The result with repeated tab lists shortened (None = nothing to shorten), and the tokens that saves."""
    tool = str(hook_input.get("tool_name") or "")
    response = hook_input.get("tool_response")
    if tool.rsplit("__", 1)[-1] not in ("computer", "browser_batch") or not isinstance(response, list):
        return None, 0
    file = _tabs_file(data_dir, hook_input)
    try:
        last = json.loads(file.read_text(encoding="utf-8"))["last"]
    except (OSError, ValueError, KeyError, TypeError):
        last = None
    new, saved = [], 0
    for block in response:
        text = block.get("text") if isinstance(block, dict) else None
        if isinstance(text, str) and TABS in text:
            at = text.rindex(TABS)
            tabs = text[at:].rstrip()
            if tabs == last and len(tabs) > len(SAME_TABS):
                block = dict(block, text=text[:at] + SAME_TABS)
                saved += (len(tabs) - len(SAME_TABS)) // 4
            last = tabs
        new.append(block)
    if last is not None:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps({"last": last}), encoding="utf-8")
    return (new, saved) if saved else (None, 0)


def forget(data_dir: Path, hook_input: dict) -> None:
    """The chat is about to be summarized: its last picture is gone, so the next one must be shown."""
    state_file(data_dir, hook_input).unlink(missing_ok=True)
    _tabs_file(data_dir, hook_input).unlink(missing_ok=True)


def shrink_screens(hook_input: dict, data_dir: Path, width: int) -> tuple[dict | None, int, int]:
    """The hook's answer (None = leave it alone), and the pictures' tokens before and after."""
    asked = _pictures_asked(str(hook_input.get("tool_name") or ""), hook_input.get("tool_input") or {})
    response = hook_input.get("tool_response")
    if not asked or not isinstance(response, list):
        return None, 0, 0
    count = sum(isinstance(b, dict) and _image_data(b) is not None for b in response)
    if not count:
        return None, 0, 0
    if count != len(asked):         # which picture belongs to which call isn't known (a step failed): be careful
        asked = [{"action": "zoom", "scale": next((a["scale"] for a in asked if a.get("scale")), None)}] * count

    file = state_file(data_dir, hook_input)
    try:
        last = json.loads(file.read_text(encoding="utf-8"))["last"]
    except (OSError, ValueError, KeyError, TypeError):
        last = None
    new, before, after, calls = [], 0, 0, iter(asked)
    for block in response:
        data = _image_data(block) if isinstance(block, dict) else None
        if data is None:
            new.append(block)
            continue
        call, raw = next(calls), base64.b64decode(data)
        same, last = last, hashlib.sha1(raw).hexdigest()
        size, cost = image_size(raw), image_tokens(raw)
        before += cost
        if call.get("scale"):
            new.append(block)
        elif same == last:
            new.append({"type": "text", "text": "[Exactly the same picture as the last one: nothing changed on the "
                                                "page. For the picture itself, ask with scale 1.]"})
            cost = NOTE_TOKENS
        elif width and size and size[0] > width and call["action"] == "screenshot" and (
                small := _smaller(raw, width)):
            new += [_with_data(block, small),
                    {"type": "text", "text": f"[Shown at {width / size[0]:.0%} to save tokens. Click coordinates are "
                                             f"in the full {size[0]}x{size[1]} frame: multiply what you read here by "
                                             f"{size[0] / width:.2f}. Small text: zoom, or ask with scale 1.]"}]
            cost = image_tokens(small) + NOTE_TOKENS
        else:
            new.append(block)
        after += cost
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"last": last}), encoding="utf-8")
    if after >= before:
        return None, 0, 0
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": new}}, before, after
