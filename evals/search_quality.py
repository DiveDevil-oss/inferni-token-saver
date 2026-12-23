"""How often does search find the right file? Run on your own projects; nothing is changed or sent anywhere.

    python evals/search_quality.py                       the settings in use
    python evals/search_quality.py --embed embeddinggemma-2
    python evals/search_quality.py --tune                also try other weights

Two kinds of questions. "commits": the subject of a commit is the question, the code files it changed are the right
answers; it leans towards words, as a subject often names what is in the code. "plain": the local model asks something
about a random piece of code without its names; it leans towards meaning. Half of each is for choosing settings (tune),
the other half only for checking them (check). The index goes in --folder, not in the one in use.
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

from inferni_token_saver import knowledge
from inferni_token_saver.config import load_config
from inferni_token_saver.files import Files
from inferni_token_saver.knowledge import Source
from inferni_token_saver.model import LocalModel
from inferni_token_saver.repomap import CODE_SUFFIXES
from inferni_token_saver.semantic import CodeIndex

TOP = 8
ASK = ("Someone who has never seen this code wants to find it. Write the one question they would ask, in plain "
       "everyday English, 8 to 16 words. No function, variable or file name from it. Just the question.\n\n")


def commit_questions(root: Path, have: set[str]) -> list[tuple[str, list[str]]]:
    log = subprocess.run(["git", "-C", str(root), "log", "--no-merges", "-n", "400", "--name-only", "--format=%x01%s"],
                         capture_output=True).stdout.decode("utf-8", "replace")
    out = []
    for block in log.split("\x01")[1:]:
        subject, *files = [line for line in block.splitlines() if line.strip()]
        good = [f for f in files if f in have]
        if 1 <= len(good) <= 3 and len(subject.split()) >= 4:
            out.append((subject, good))
    return out[:40]


def main() -> None:
    options = argparse.ArgumentParser()
    options.add_argument("--embed")
    options.add_argument("--folder", type=Path, default=Path(tempfile.gettempdir()) / "inferni-search-quality")
    options.add_argument("--plain", type=int, default=80, help="how many plain questions")
    options.add_argument("--tune", action="store_true")
    options.add_argument("--skip", nargs="*", default=[], help="project folders to leave out")
    ask = options.parse_args()
    cfg = load_config()
    model = LocalModel(cfg)
    embed = ask.embed or cfg.embed_model
    ask.folder.mkdir(parents=True, exist_ok=True)
    index = CodeIndex(Files(cfg.roots), model, embed, ask.folder / embed.replace(":", "-"))
    work = cfg.workspace.resolve()
    sources = [Source(str(p), "project", p) for p in sorted(work.iterdir())
               if (p / ".git").exists() and p.name not in ask.skip]
    started = time.time()
    index.fill(sources)
    print(f"{embed}: indexed in {time.time() - started:.0f} s", flush=True)

    kept = ask.folder / "questions.json"
    with index.db.open() as db:
        if kept.is_file():
            cases = json.loads(kept.read_text("utf-8"))
        else:
            cases, pieces = [], []
            for s in sources:
                have = {rel for rel in index.db.known(db, s.key) if Path(rel).suffix in CODE_SUFFIXES}
                cases += [["commits", s.key, q, good] for q, good in commit_questions(s.root, have)]
                pieces += [(s, *row) for row in db.execute("SELECT rel, first, last FROM chunks WHERE source = ?",
                                                           (s.key,))
                           if row[0] in have and row[2] - row[1] > 12]
            pick = random.Random(1)
            by_project: dict[str, list] = {}
            for piece in pieces:
                by_project.setdefault(piece[0].key, []).append(piece)
            for n in range(ask.plain):
                s, rel, a, b = pick.choice(by_project[sorted(by_project)[n % len(by_project)]])
                r = httpx.post(f"{model.backend().url}/api/chat", timeout=120, json={
                    "model": cfg.model, "stream": False, "think": False,
                    "messages": [{"role": "user", "content": ASK + index._text(s.root / rel, a, b)[:2500]}]})
                cases.append(["plain", s.key, r.json()["message"]["content"].strip().strip('"'), [rel]])
            pick.shuffle(cases)
            kept.write_text(json.dumps(cases, indent=1), "utf-8")

        vectors: list[list[float]] = []
        for i in range(0, len(cases), 32):
            vectors += model.embed([c[2] for c in cases[i:i + 32]], embed, query=True)
        lists = [(index.db.with_words(db, [c[1]], c[2], knowledge.POOL),
                  index.db.nearest(db, [c[1]], v, knowledge.POOL))
                 for c, v in zip(cases, vectors, strict=True)]
        files = dict(db.execute("SELECT id, rel FROM chunks").fetchall())

    def score(weight: float, soft: float, part: int) -> dict[str, tuple[float, float, float]]:
        out = {}
        for kind in ("commits", "plain"):
            first = top = mrr = n = 0
            for at, (case, (words, near)) in enumerate(zip(cases, lists, strict=True)):
                if case[0] != kind or at % 2 != part:
                    continue
                points: dict[int, float] = {}
                for ids, much in ((words, weight), (near, 1.0 if weight < 99 else 0.0)):
                    for place, i in enumerate(ids if much else []):
                        points[i] = points.get(i, 0) + much / (soft + place)
                # Files that aren't code may take a place, as in real use
                got = list(dict.fromkeys(files[i] for i in sorted(points, key=lambda i: -points[i])[:TOP]))
                place = next((p for p, f in enumerate(got, 1) if f in case[3]), 0)
                n, first, top, mrr = n + 1, first + (place == 1), top + bool(place), mrr + (1 / place if place else 0)
            out[kind] = (first / n, top / n, mrr / n)
        return out

    def show(name: str, weight: float, soft: float) -> None:
        for part, half in enumerate(("tune", "check")):
            s = score(weight, soft, part)
            print(f"{name:22} {half:5} " + "  ".join(
                f"{k}: first {a:4.0%} top {TOP} {b:4.0%} mrr {m:.3f}" for k, (a, b, m) in s.items()), flush=True)

    print(len(cases), "questions")
    show("meaning only", 0, 60)
    show("words only", 99, 60)
    show("both, as set", knowledge.WORDS_WEIGHT, knowledge.RANK_SOFTENER)
    if ask.tune:
        tries = []
        for weight in (0.5, 0.75, 1, 1.5, 2, 3, 4):
            for soft in (3, 10, 20, 60):
                s = score(weight, soft, 0)
                tries.append((round(sum(m + b for _a, b, m in s.values()) / 4, 4), weight, soft))
        for _mark, weight, soft in sorted(tries, reverse=True)[:4]:
            show(f"weight {weight} soft {soft}", weight, soft)


if __name__ == "__main__":
    main()
