"""Compare local models on the jobs Inferni AI gives them. Every answer is checked by code, not by another model.

    python evals/compare_models.py gemma4:12b qwen3.5:9b        main models, on the graphics card
    python evals/compare_models.py --cpu gemma3:1b qwen3.5:2b   small models, without the graphics card
    python evals/compare_models.py --embed nomic-embed-text embeddinggemma

Uses only invented text. Never downloads a model. Results are added to evals/model_results.json.
"""

import argparse
import json
import math
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

OLLAMA = "http://127.0.0.1:11434"
RESULTS = Path(__file__).with_name("model_results.json")
CONTEXT = 32768

CODE = [
    ("Write a Python function `merge_ranges(ranges)`: takes a list of (start, end) integer tuples in any order and returns a "
     "sorted list of tuples where overlapping or touching ranges are merged. (1, 3) and (3, 5) touch; (1, 3) and (4, 5) don't.",
     "assert merge_ranges([])==[]\nassert merge_ranges([(4,5),(1,3)])==[(1,3),(4,5)]\n"
     "assert merge_ranges([(3,5),(1,3),(2,2)])==[(1,5)]\nassert merge_ranges([(1,10),(2,3)])==[(1,10)]"),
    ("Write a Python function `parse_duration(text)`: turns strings like '1h 30m', '45s', '2d4h' or '90' (plain number = seconds) "
     "into whole seconds. Units d, h, m, s, upper or lower case. Raise ValueError for anything else, including an empty string.",
     "assert parse_duration('1h 30m')==5400\nassert parse_duration('2D4h')==187200\nassert parse_duration('90')==90\n"
     "for bad in ('','abc','5x','1h foo','h'):\n    try: parse_duration(bad)\n    except ValueError: continue\n    raise AssertionError(bad)"),
    ("Write a Python class `Limiter(limit, seconds, clock)`: `allow(who)` returns True when `who` made fewer than `limit` allowed "
     "calls in the last `seconds` seconds (sliding window; a call exactly `seconds` old no longer counts), otherwise False. "
     "Refused calls don't count. `clock` is a function that returns the time in seconds.",
     "now=[0]\nl=Limiter(2,10,lambda:now[0])\nassert l.allow('a') and l.allow('a') and not l.allow('a') and l.allow('b')\n"
     "now[0]=9.9\nassert not l.allow('a')\nnow[0]=10\nassert l.allow('a') and l.allow('a') and not l.allow('a')"),
    ("Write a Python function `safe_join(base, name)`: returns the full path (a pathlib.Path) of `name` inside the folder `base`, "
     "and raises ValueError if the result would be outside `base` (for example through '..' or an absolute path) or is `base` itself.",
     "import tempfile,pathlib\nb=pathlib.Path(tempfile.gettempdir()).resolve()/'base'\n"
     "assert pathlib.Path(safe_join(str(b),'a/b.txt'))==b/'a'/'b.txt'\nassert pathlib.Path(safe_join(str(b),'a/../c'))==b/'c'\n"
     "for bad in ('../x','a/../../x','../base2/x',str(b.parent/'y'),'.'):\n    try: safe_join(str(b),bad)\n"
     "    except ValueError: continue\n    raise AssertionError(bad)"),
    ("This Python function should return the n most common words, most common first and ties in alphabetical order, ignoring case. "
     "It has bugs. Return the fixed function with the same name.\n\ndef top_words(text, n):\n    counts = {}\n"
     "    for word in text.split(' '):\n        counts[word] = counts.get(word, 1) + 1\n"
     "    return sorted(counts, key=lambda w: counts[w])[:n]",
     "assert top_words('b a B c',2)==['b','a']\nassert top_words('x\\ny  y\\tz',3)==['y','x','z']\nassert top_words('',3)==[]"),
]

HARD_CODE = [
    ("Write a Python function `next_run(cron, after)`: `cron` is 'minute hour day month weekday' where each field is '*', a number, a "
     "list like '1,15', a range like '1-5' or a step like '*/15'. Weekday 0 and 7 are both Sunday. `after` is a naive datetime; return "
     "the first matching datetime strictly later than `after`, with seconds 0. As in real cron, when day and weekday are both not '*', "
     "a day matches if either one matches. Return None if nothing matches within 5 years. Use only the standard library.",
     "from datetime import datetime as D\nassert next_run('*/15 * * * *',D(2026,1,1,0,0,30))==D(2026,1,1,0,15)\n"
     "assert next_run('0 9 * * 1-5',D(2026,1,2,9,0))==D(2026,1,5,9,0)\nassert next_run('0 0 13 * 5',D(2026,1,1))==D(2026,1,2)\n"
     "assert next_run('30 4 29 2 *',D(2026,1,1))==D(2028,2,29,4,30)\nassert next_run('0 0 31 2 *',D(2026,1,1)) is None\n"
     "assert next_run('0 0 * * 7',D(2026,1,1))==D(2026,1,4)"),
    ("Write a Python function `calc(text)`: works out an arithmetic expression with + - * / ** ( ), decimals, spaces and unary minus, "
     "without eval, exec or ast. ** is right-associative and binds tighter than a unary minus on its left (-2**2 is -4) but allows one on "
     "its right (2**-1 is 0.5). Raise ValueError for anything malformed, including an empty string.",
     "assert calc('1 + 2*3')==7\nassert calc('-2**2')==-4\nassert calc('2**3**2')==512\nassert calc('2**-1')==0.5\n"
     "assert calc('-(3 - 5) * .5')==1\nassert calc('8/4/2')==1\nassert calc('2--3')==5\n"
     "for bad in ('','1+','(1','1 2','2*/3','abc',')('):\n    try: calc(bad)\n    except ValueError: continue\n    raise AssertionError(bad)"),
    ("Write a Python function `diff_lines(old, new)`: both are lists of strings. Return a shortest edit script as a list of (sign, line) "
     "with sign ' ' for kept, '-' for removed and '+' for added, in order, with removals before additions where both are at the same "
     "place. It must handle two lists of 2000 lines within 5 seconds. Don't use difflib.",
     "import random,time\ndef ok(a,b):\n    d=diff_lines(a,b)\n    assert [l for s,l in d if s in ' -']==a and [l for s,l in d if s in ' +']==b\n"
     "    return sum(s!=' ' for s,l in d)\nassert ok([],[])==0\nassert ok(list('ABCABBA'),list('CBABAC'))==5\n"
     "assert [tuple(x) for x in diff_lines(['a','x','c'],['a','y','c'])]==[(' ','a'),('-','x'),('+','y'),(' ','c')]\n"
     "r=random.Random(1); a=[str(r.randint(0,50)) for _ in range(2000)]; b=[x for x in a if r.random()>.1]\nt=time.time()\n"
     "assert ok(a,b)==len(a)-len(b) and time.time()-t<5"),
    ("This asyncio cache should call `load(key)` once per key even when many tasks ask at the same time, keep the value for `ttl` seconds "
     "of `clock()`, and never keep a failure (every waiting task gets the error, the next call tries again). One key must not hold up "
     "another. It has bugs. Return the whole fixed class with the same names.\n\nimport asyncio\n\nclass Cache:\n"
     "    def __init__(self, load, ttl, clock):\n        self.load, self.ttl, self.clock = load, ttl, clock\n        self.data = {}\n\n"
     "    async def get(self, key):\n        if key in self.data and self.data[key][0] > self.clock():\n            return self.data[key][1]\n"
     "        value = await self.load(key)\n        self.data[key] = (self.ttl, value)\n        return value",
     "now=[100]; calls=[]\nasync def load(k):\n    calls.append(k); await asyncio.sleep(.05)\n    if k=='bad': raise KeyError(k)\n    return k*2\n"
     "async def main():\n    c=Cache(load,10,lambda:now[0])\n    assert await asyncio.gather(*[c.get('a') for _ in range(5)])==['aa']*5\n"
     "    assert calls==['a']\n    now[0]=109; await c.get('a'); assert calls==['a']\n    now[0]=111; await c.get('a'); assert calls==['a','a']\n"
     "    calls.clear(); r=await asyncio.gather(*[c.get('bad') for _ in range(3)],return_exceptions=True)\n"
     "    assert all(isinstance(x,KeyError) for x in r) and calls==['bad']\n    try: await c.get('bad')\n    except KeyError: pass\n"
     "    assert calls==['bad']*2\nasyncio.run(main())"),
]
TRANSLATE = [  # text, groups of words of which one must be in the answer, words that mean it went wrong
    ("Italian", "Ci vediamo domani sera alle nove, ma porta tu le birre perché io sono al verde.",
     [["tomorrow"], ["nine", "9"], ["beer"], ["broke", "no money", "skint", "out of money"]], ["green"]),
    ("Dutch", "Kun je de server even herstarten? Hij ligt er sinds gisteravond uit en niemand kan inloggen.",
     [["restart", "reboot"], ["last night", "yesterday evening"], ["log in", "login", "sign in"]], []),
    ("Polish", "Nie mam teraz czasu, odezwę się pojutrze i wtedy ustalimy szczegóły.",
     [["time"], ["day after tomorrow"], ["details"]], []),
    ("Italian", "In bocca al lupo per l'esame! Se ti danno buca anche stavolta, fammi un fischio.",
     [["good luck", "break a leg", "best of luck"], ["stand you up", "stood up", "bail", "flake", "don't show", "no-show", "blow you off", "ditch"],
      ["let me know", "give me a shout", "shout", "call me", "holler", "give me a ring", "hit me up", "buzz"]], ["wolf", "whistle", "hole"]),
    ("Dutch", "Nu komt de aap uit de mouw: hij had de hele tijd al een andere baan op het oog. Daar kun je gif op innemen.",
     [["job"], ["eye on", "sights on", "in mind", "lined up"], ["bet", "count on", "guarantee", "sure", "certain"]], ["monkey", "sleeve", "poison"]),
    ("Polish", "Nie rób z igły widły, to tylko bułka z masłem. Jutro będzie po ptakach, więc zróbmy to dziś.",
     [["mountain out of", "big deal", "exaggerat", "blow", "fuss"], ["piece of cake", "easy", "breeze", "cakewalk"],
      ["too late", "over", "missed"], ["today"]], ["needle", "butter", "bird", "pitchfork"]),
]

SORT = {"FREESHIP: no delivery costs on any order": "delivery", "20% off all trainers": "percent",
        "£10 off when you spend £50": "amount", "Complimentary mini perfume with your order": "gift",
        "Half price on the second pair": "percent", "Next day postage on us": "delivery",
        "Save €5 on your first box": "amount", "Free tote bag over £30": "gift"}


def make_log(lines: int, seed: int = 7) -> str:
    """A noisy log. The first real cause is a full disk; louder errors follow from it."""
    dice, rows = random.Random(seed), []
    for i in range(lines):
        clock = f"2026-03-04 {i // 3600 % 24:02}:{i // 60 % 60:02}:{i % 60:02}"
        rows.append(f"{clock} INFO  worker-{dice.randint(1, 9)} job {dice.randint(1000, 9999)} done in {dice.randint(5, 900)} ms")
    at = int(lines * .62)
    rows[at] = rows[at][:20] + "ERROR backup: OSError: [Errno 28] No space left on device: 'F:\\\\exports\\\\night-417.zip'"
    for i in range(at + 3, lines, 9):
        rows[i] = rows[i][:20] + "ERROR web: 503 Service Unavailable: database is read-only"
    rows[lines // 5] = rows[lines // 5][:20] + "WARN  mail: slow answer from smtp (2100 ms), retried, ok"
    return "\n".join(rows)


def note_text() -> str:
    """A long note with facts spread through it, and near misses next to them."""
    dice = random.Random(3)
    names = ["Alder", "Birch", "Cedar", "Dogwood", "Elm", "Fir", "Ginkgo", "Hazel", "Ivy", "Juniper", "Larch", "Maple"]
    parts = []
    for i in range(170):
        name = f"{names[i % 12]}-{i // 12 + 1}"
        parts.append(f"## Service {name}\nService {name} listens on port {7000 + i * 7} and is restarted every {dice.randint(2, 28)} days. "
                     f"Its owner is team {dice.choice(['Red', 'Blue', 'Grey', 'Gold'])}. The log is kept for {dice.randint(10, 90)} days. "
                     f"It was moved from the old rack in {2015 + i % 10}, and nothing depends on it at night.")
    parts[131] += " Exception: it must never be restarted on a Friday, because payroll runs then."
    return "\n\n".join(parts)


def post(path: str, body: dict, timeout: int = 400) -> dict:
    ask = urllib.request.Request(OLLAMA + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(ask, timeout=timeout) as answer:
        return json.load(answer)


class Model:
    def __init__(self, name: str, cpu: bool, think, seed: int = 1):
        self.name, self.cpu, self.think, self.seed = name, cpu, think, seed
        self.tokens = self.seconds = self.read = self.read_seconds = self.cut = 0
        self.thinks = "thinking" in post("/api/show", {"model": name}).get("capabilities", [])

    def ask(self, prompt: str, as_json: bool = False, most: int = 1500) -> str:
        # No temperature here: each model runs with its own settings. At 0, thinking models repeat themselves without end.
        options = {"seed": self.seed, "num_ctx": 8192 if self.cpu else CONTEXT, "num_predict": most}
        if self.cpu:
            options["num_gpu"] = 0
        body = {"model": self.name, "stream": False, "keep_alive": "5m", "options": options,
                "messages": [{"role": "user", "content": prompt}]}
        if self.thinks:
            body["think"] = self.think
            if self.think:
                options["num_predict"] = most + 14000  # with 3000 a model that thinks long never got to its answer
        if as_json:
            body["format"] = "json"
        got = post("/api/chat", body)
        self.tokens += got.get("eval_count", 0)
        self.cut += got.get("done_reason") == "length"
        self.seconds += got.get("eval_duration", 0) / 1e9
        self.read += got.get("prompt_eval_count", 0)
        self.read_seconds += got.get("prompt_eval_duration", 0) / 1e9
        return got["message"]["content"].strip()


def runs(answer: str, checks: str) -> bool:
    """Run the model's code with the checks in a separate Python, in an empty folder, for at most 10 seconds."""
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", answer, re.S)
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder, "answer.py")
        file.write_text(("\n\n".join(blocks) if blocks else answer) + "\n\n" + checks + "\nprint('ALL GOOD')\n", encoding="utf-8")
        try:
            done = subprocess.run([sys.executable, "-I", str(file)], cwd=folder, capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            return False
    return done.returncode == 0 and done.stdout.strip().endswith("ALL GOOD")


def as_dict(answer: str) -> dict:
    try:
        found = json.loads(answer)
        return found if isinstance(found, dict) else {}
    except ValueError:
        return {}


def test_code(model: Model):
    for task, checks in CODE:
        yield runs(model.ask(task + "\n\nAnswer with one Python code block only, no examples."), checks)


def test_log(model: Model):
    log = make_log(110 if model.cpu else 420)
    got = as_dict(model.ask("Read this log. Answer in JSON with: cause (the first real problem that explains the later errors, one "
                            "sentence), file (the full path named in that error), later_error (the error that keeps repeating "
                            f"after it).\n\n{log}", True))
    yield bool(re.search(r"space|disk full|errno 28", str(got.get("cause")), re.I))
    yield "night-417.zip" in str(got.get("file"))
    yield bool(re.search(r"503|read-only", str(got.get("later_error")), re.I))


def test_facts(model: Model):
    note = note_text()
    if model.cpu:
        parts = note.split("\n\n")
        note = "\n\n".join(parts[110:140])
    asks = {"a": "On which port does service Maple-11 listen? (number)", "b": "Which service must not be restarted on a Friday?",
            "c": "Why not on a Friday? (one word)", "d": "What is the admin password of service Elm-11?"}
    got = as_dict(model.ask(f"{note}\n\n---\nAnswer from the text above only, in JSON with keys a, b, c, d. If the text doesn't say, "
                            "the value is \"not in the text\".\n" + "\n".join(f"{k}: {v}" for k, v in asks.items()), True))
    yield str(got.get("a")).strip() == str(7000 + 131 * 7)
    yield "maple-11" in str(got.get("b")).lower()
    yield "payroll" in str(got.get("c")).lower()
    yield "not in the text" in str(got.get("d")).lower()


def test_translate(model: Model):
    for language, text, wanted, wrong in TRANSLATE:
        got = model.ask(f"Translate this {language} chat message into natural English. Answer with the translation only.\n\n{text}",
                        most=200).lower()
        yield all(any(word in got for word in group) for group in wanted) and not any(word in got for word in wrong)


def test_sort(model: Model):
    offers = list(SORT)
    got = as_dict(model.ask("Sort each offer into one kind: delivery, percent, amount (money off) or gift. Answer in JSON: the "
                            "number of the offer as key, the kind as value.\n"
                            + "\n".join(f"{i}: {offer}" for i, offer in enumerate(offers, 1)), True))
    for i, offer in enumerate(offers, 1):
        yield str(got.get(str(i))).lower() == SORT[offer]


def test_commit(model: Model):
    diff = ("--- a/app/limits.py\n+++ b/app/limits.py\n@@ -15,3 +15,3 @@\n-LIMITS = {\"all\": (400, 3000),\n+LIMITS = {\"all\": (200, 1500),\n"
            "@@ -60,2 +60,4 @@\n     def wait(self) -> int:\n-        return HOUR\n+        # time left in this hour, not a full hour\n"
            "+        return HOUR - int(self.clock() % HOUR)\n")
    got = model.ask("Write a git commit message for this diff: one line of at most 72 characters, plain words, no prefix like 'fix:', "
                    f"no quotes, no full stop. Answer with that line only.\n\n{diff}", most=200)
    yield "\n" not in got and len(got) <= 72 and not re.match(r"\w+(\(.*\))?:", got) and got[-1:] not in ".\"'`" and got[:1] not in "\"'`"
    yield bool(re.search(r"limit", got, re.I))


def test_hard_code(model: Model):
    for task, checks in HARD_CODE:
        yield runs(model.ask(task + "\n\nAnswer with one Python code block only, no examples.", most=3000), checks)


def test_reason(model: Model):
    """Questions that need several places in the text."""
    dice = random.Random(11)
    teams, rows = ["Red", "Blue", "Grey", "Gold"], []
    for i in range(24):
        rows.append((f"job-{i + 1:02}", dice.choice(teams), dice.randint(10, 99), dice.choice(["done", "failed", "waiting"])))
    text = "\n".join(f"{n}: team {t}, {m} minutes, {s}" for n, t, m, s in rows)
    text += "\nCorrection: job-07 was done after all, and job-12 belongs to team Gold."
    rows = [(n, "Gold" if n == "job-12" else t, m, "done" if n == "job-07" else s) for n, t, m, s in rows]
    asks = {"a": "Which jobs of team Gold failed? (list of job names)", "b": "Which job that is done took the longest? (job name)",
            "c": "How many jobs does team Blue have? (number)", "d": "How many jobs are waiting? (number)"}
    got = as_dict(model.ask(f"{text}\n\n---\nTake the correction into account. Answer in JSON with keys a, b, c, d.\n"
                            + "\n".join(f"{k}: {v}" for k, v in asks.items()), True))
    yield sorted(got["a"] if isinstance(got.get("a"), list) else []) == [n for n, t, _, s in rows if t == "Gold" and s == "failed"]
    yield got.get("b") in [n for n, _, m, s in rows if s == "done" and m == max(m for _, _, m, s in rows if s == "done")]
    yield str(got.get("c")) == str(sum(t == "Blue" for _, t, _, _ in rows))
    yield str(got.get("d")) == str(sum(s == "waiting" for *_, s in rows))


TESTS = {"code": test_code, "hard_code": test_hard_code, "reason": test_reason, "log": test_log, "facts": test_facts, "translate": test_translate, "sort": test_sort, "commit": test_commit}


def gpu_share(name: str) -> int | None:
    with urllib.request.urlopen(OLLAMA + "/api/ps", timeout=10) as answer:
        for row in json.load(answer)["models"]:
            if row["name"] == name and row.get("size"):
                return round(100 * row.get("size_vram", 0) / row["size"])
    return None


def compare(name: str, cpu: bool, think, only=None, seed: int = 1) -> dict:
    model, started = Model(name, cpu, think, seed), time.time()
    model.ask("Say hi.", most=5)  # loading is measured on its own
    result = {"model": name, "cpu": cpu, "think": think if model.thinks else None, "seed": seed,
              "load_s": round(time.time() - started, 1)}
    model.tokens = model.seconds = model.read = model.read_seconds = model.cut = 0
    started = time.time()
    for test, run in TESTS.items():
        if only and test not in only:
            continue
        marks = [bool(mark) for mark in run(model)]
        result[test] = f"{sum(marks)}/{len(marks)}"
        result.setdefault("parts", []).append(sum(marks) / len(marks))
    result["score"] = round(100 * sum(result["parts"]) / len(result.pop("parts")))  # every job counts the same
    if only:
        result["only"] = only  # the score is of these jobs, so not comparable with a full run
    result.update(cut=model.cut, total_s=round(time.time() - started, 1), write_tok_s=round(model.tokens / (model.seconds or 1)),
                  read_tok_s=round(model.read / (model.read_seconds or 1)), gpu_percent=gpu_share(name))
    post("/api/generate", {"model": name, "keep_alive": 0})
    return result


SEARCH = [  # question, the text that answers it
    ("stop one visitor from asking too often", "def allow(who): return False when this address made more calls this hour than its limit"),
    ("where is the backup of the game world made", "Zips the Minecraft server folder every night and keeps the last fourteen"),
    ("sign in with a chat account", "OAuth2 callback: swap the Discord code for a token and start a session"),
    ("send a message when an app goes down", "Posts to the Discord webhook if a tile has been red for two checks"),
    ("find the cheapest place to fill up the car", "Ranks petrol stations by litre price plus the cost of driving there"),
    ("same voucher listed twice", "dedupe(offers): drops a deal whose amounts and product words match an earlier one"),
    ("don't translate text that is already in my language", "already_in(text, language): True if the reply needs no translation"),
    ("turn the ad blocker off for a while", "gift.py pauses DNS filtering for sixty minutes"),
    ("how long until the limit is over", "wait(): seconds left in the running hour"),
    ("restart a program on the other computer", "App Manager client: stop, start and check a process on the server"),
    ("remember fixes so the mistake isn't made again", "record_lesson: stores what was wrong and what is right, matched by meaning"),
    ("make long command output shorter", "squash(text): keeps errors and the last lines, parks the rest in a file"),
]
PREFIX = {"nomic-embed-text": ("search_query: ", "search_document: "),
          "embeddinggemma": ("task: search result | query: ", "title: none | text: "),
          "qwen3-embedding": ("Instruct: Given a question, find the code or note that answers it\nQuery: ", "")}


def compare_embed(name: str) -> dict:
    ask, tell = PREFIX.get(name.split(":")[0], ("", ""))
    post("/api/embed", {"model": name, "input": "warm up"})
    started = time.time()
    vectors = post("/api/embed", {"model": name, "input": [ask + q for q, _ in SEARCH] + [tell + t for _, t in SEARCH]})["embeddings"]
    took = time.time() - started

    def near(a, b):
        return sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))

    questions, texts = vectors[:len(SEARCH)], vectors[len(SEARCH):]
    places = [sorted(range(len(texts)), key=lambda j: -near(q, texts[j])).index(i) + 1 for i, q in enumerate(questions)]
    return {"model": name, "embed": True, "first": f"{places.count(1)}/{len(places)}",
            "mrr": round(sum(1 / place for place in places) / len(places), 3), "ms": round(took * 1000), "size": len(texts[0])}


def main():
    options = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    options.add_argument("models", nargs="+")
    options.add_argument("--cpu", action="store_true", help="without the graphics card, with shorter texts")
    options.add_argument("--embed", action="store_true", help="compare embedding models")
    options.add_argument("--only", nargs="+", choices=list(TESTS), help="just these jobs (put it after the models)")
    options.add_argument("--seed", type=int, default=1, help="another number = another try, to see how much is luck")
    options.add_argument("--think", default="off", choices=["off", "low", "on"], help="for models that can think")
    ask = options.parse_args()
    results = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else []
    for name in ask.models:
        try:
            result = compare_embed(name) if ask.embed else compare(name, ask.cpu, {"off": False, "on": True}.get(ask.think, ask.think), ask.only, ask.seed)
        except (OSError, KeyError, ValueError) as error:  # not installed, or Ollama gave no proper answer
            print(json.dumps({"model": name, "error": str(error)}), flush=True)
            continue
        print(json.dumps(result), flush=True)
        results.append({"when": time.strftime("%Y-%m-%d %H:%M"), **result})
        RESULTS.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
