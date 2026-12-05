"""Score Inferni Token Saver against questions with known answers, using the real local model.

    python evals/run_evals.py --base C:/Users/you/PycharmProjects [--only id1,id2] [--save results.json]

Each case's answer ("summary", or "explanation" for check_log) must match every "must" pattern and no
"must_not" pattern. Claims the tool itself marked as unverified don't count towards the answer. It also
reports how many tokens Claude would read (the whole tool result) against the source, and the time taken.
Savings are recorded in a throwaway folder, not your real tally.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import tempfile
import time
from pathlib import Path

import anyio
from mcp.client import Client

from inferni_token_saver.config import load_config
from inferni_token_saver.files import estimate_tokens
from inferni_token_saver.server import build_server

HERE = Path(__file__).parent


def answer_text(tool: str, out: dict) -> str:
    return str(out.get("explanation" if tool == "check_log" else "summary") or "")


def score(case: dict, text: str) -> list[str]:
    problems = [f"missing {p!r}" for p in case.get("must", []) if not re.search(p, text, re.M)]
    problems += [f"has {p!r}" for p in case.get("must_not", []) if re.search(p, text, re.M)]
    return problems


async def run(base: Path, cases: list[dict], context: int | None = None) -> list[dict]:
    with tempfile.TemporaryDirectory() as data:
        cfg = load_config(None, roots=[str(base)])
        cfg.data_dir = Path(data)
        if context:
            cfg.context_tokens = context
        results = []
        async with Client(build_server(cfg)) as c:
            for case in cases:
                args = dict(case["args"])
                args["path"] = str(base / args["path"])
                t = time.time()
                r = await c.call_tool(case["tool"], args)
                secs = time.time() - t
                if r.is_error:
                    results.append({"id": case["id"], "ok": False, "problems": [r.content[0].text], "secs": secs})
                    continue
                out = r.structured_content or {}
                text = answer_text(case["tool"], out)
                problems = score(case, text)
                sent = estimate_tokens(json.dumps(out, ensure_ascii=False))
                source = ((out.get("tokens") or {}).get("source_estimate")
                          or out.get("savings", {}).get("this_call", 0) + sent)
                results.append({"id": case["id"], "ok": not problems, "problems": problems, "secs": round(secs, 1),
                                "source_tokens": source, "claude_reads": sent,
                                "check": out.get("check"), "answer": text[:600],
                                "unverified": out.get("unverified", [])})
                mark = "PASS" if not problems else "FAIL"
                print(f"{mark}  {case['id']:<22} {secs:5.1f}s  reads {sent:>5} of {source:>6} tokens"
                      + ("" if not problems else "  " + "; ".join(problems)), flush=True)
        return results


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, type=Path, help="Folder the case paths are relative to")
    ap.add_argument("--cases", type=Path, default=HERE / "cases.json")
    ap.add_argument("--only", help="Comma-separated case ids")
    ap.add_argument("--save", type=Path, help="Write the full results here as JSON")
    ap.add_argument("--context", type=int, help="Override context_tokens (how much the model reads at once)")
    a = ap.parse_args()
    cases = json.loads(a.cases.read_text(encoding="utf-8"))["cases"]
    if a.only:
        wanted = set(a.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    results = anyio.run(run, a.base.resolve(), cases, a.context)
    passed = sum(r["ok"] for r in results)
    src = sum(r.get("source_tokens", 0) for r in results)
    read = sum(r.get("claude_reads", 0) for r in results)
    secs = sum(r["secs"] for r in results)
    print(f"\n{passed}/{len(results)} correct · Claude reads {read:,} of {src:,} tokens "
          f"({100 - 100 * read // max(src, 1)}% saved) · {secs:.0f}s in all")
    if a.save:
        a.save.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
