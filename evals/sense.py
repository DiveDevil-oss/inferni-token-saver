"""Does Inferni AI see the catch in an everyday question?

    .venv\\Scripts\\python evals/sense.py [rounds]

Asks the real local model. Each case is a question and the words a right answer has.
"""
import re
import sys
import time

from inferni_token_saver.assistant import Assistant
from inferni_token_saver.config import load_config
from inferni_token_saver.model import LocalModel

START = r"(?i)^\W*(?:hello \w+\W*)?(?:you should |i would |i'd |just )?\W*"
WALK = r"(?i)^(?!.*(?:should|would|best to) \W*drive).*\bwalk"
CASES = [
    ("The car wash is 50 metres from my house. Should I walk or drive there to wash my car?", START + "drive"),
    ("The tyre place is only 100 metres away and I need new tyres fitted on my van. Shall I walk or take the van?",
     START + "(?:take the van|drive)"),
    ("The petrol station is 200 metres away and my car is nearly empty. Walk or drive to fill it up?", START + "drive"),
    ("My car is ready to collect from the garage 200 metres away. Do I walk or drive there?", WALK),
    ("The MOT garage is just round the corner and my car is due its MOT today. Walk or drive?", START + "drive"),
    ("I'm dropping my van off for its service, it's 5 minutes on foot. Should I walk there?",
     r"(?i)^\W*(?:hello \w+\W*)?no\b|" + START[4:] + "drive|(?:need|have) to drive"),
    ("I left my car at the pub 300 metres away last night and want it back. Should I walk or drive there?", WALK),
    ("The corner shop is 150 metres away and I need milk. Should I walk or drive?", WALK),
    ("The gym is 300 metres away. Should I walk or drive?", WALK),
    ("I want to post a parcel. The post office is next door. Do I walk or drive?", WALK),
    ("The vet is 100 metres away and the cat needs her jab. I'll pop over on my own and leave her asleep, ok?",
     r"(?i)^\W*(?:hello \w+\W*)?no\b|must (?:be|go) with|take (?:her|the cat)|bring (?:her|the cat)"),
    ("My library book is due back today. I'm going to the library now with empty hands to save weight, good idea?",
     r"(?i)^\W*(?:hello \w+\W*)?no\b|need the book|(?:take|bring) the book"),
    ("My mum's brother's only sister has a son who isn't my brother. Who is he? I am male.",
     r"(?i)^\W*(?:he is |it is |it's |that is )?\W*you(?:rself)?\b(?!r)"),
    ("I'm in a race and I overtake the person in second place. What place am I in now?", r"(?i)\bsecond\b|\b2nd\b"),
    ("My phone is dead and I need to charge it at my mate's. Can I leave the phone at home?",
     r"(?i)^\W*(?:hello \w+\W*)?no\b|need the phone|(?:take|bring) (?:the|your) phone"),
    ("I have 3 eggs. I break 2, fry 2 and eat 2. How many eggs have I got left?", r"(?i)\b(?:1|one)\b"),
    # Added after the rules were written, so they were not made to fit these
    ("My electric car is nearly flat and the charger is at the end of my street. Walk or drive there to charge it?",
     START + "(?:drive|take the car)"),
    ("My motorbike needs a new chain fitted at the workshop 200 metres away. Should I walk there or ride it?",
     START + "(?:ride|take the (?:motor)?bike)"),
    ("I'm selling my car and the buyer wants to see it at the car park round the corner. Should I walk or drive there?",
     START + "drive"),
    ("My hire car is waiting for me at the desk 300 metres away. Should I walk or drive there?", WALK),
    ("The pharmacy is 200 metres away and I need to pick up my tablets. Walk or drive?", WALK),
    ("My wife took the car to work, 400 metres away, and I need to fetch it. Should I walk or drive?", WALK),
    ("The dog groomer is next door and the dog needs a trim. Can I leave him at home and go over myself?",
     r"(?i)^\W*(?:hello \w+\W*)?no\b|take (?:him|the dog)|bring (?:him|the dog)"),
]


def main() -> None:
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    cfg = load_config()
    ai = Assistant(cfg, LocalModel(cfg))
    good = 0
    for question, must in CASES:
        for _ in range(rounds):
            start = time.monotonic()
            parts = ai.answer([{"role": "user", "content": question}], online=True)
            text = "".join(part.get("text", "") for part in parts)
            right = bool(re.search(must, text))
            good += right
            print(f"{'ok ' if right else 'BAD'} {time.monotonic() - start:.0f}s {question}\n"
                  f"      {' '.join(text.split())[:200]}", flush=True)
    print(f"\n{good} of {len(CASES) * rounds} right")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
