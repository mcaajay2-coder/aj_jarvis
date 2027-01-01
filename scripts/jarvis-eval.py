"""Measure how well Jarvis plans: each request in jarvis/questions.txt against the steps it must lead to. Nothing is carried out.

Without options only the part that this PC understands by itself is checked. With --model, the other requests go to Groq with the
saved key, one call each. The free plan has about 100 calls a day per model, so --most limits them and a pause keeps to the minute limit.
"""

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jarvis import brain, phrases, providers, voices, web  # noqa: E402


def questions():
    for line in (Path(brain.__file__).parent / "questions.txt").read_text("utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            who, said, wanted = line.split(" | ")
            yield who.strip(), said.strip(), wanted.strip()


def fits(steps, wanted):
    got = [f"{step['do']}:{step['target']}" for step in steps or []]
    if re.fullmatch(wanted, " + ".join(got) or "answer", re.I):
        return True
    parts = wanted.split(" + ")
    return len(parts) == len(got) and all(re.fullmatch(part, one, re.I) for part, one in zip(parts, got))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    options = argparse.ArgumentParser()
    options.add_argument("--model", help="Groq model, for example openai/gpt-oss-20b")
    options.add_argument("--most", type=int, default=20, help="most calls to make")
    options.add_argument("--skip", type=int, default=0, help="planner requests to leave out at the start")
    options.add_argument("--only", default="", help="only requests that match this regular expression")
    options.add_argument("--pause", type=float, default=16, help="seconds from one call to the next")
    options = options.parse_args()
    rows = list(questions())
    own = [(said, wanted, phrases.understand(said, web.timely)) for who, said, wanted in rows if who == "pc"]
    right = sum(bool(steps) and fits(steps, wanted) for _, wanted, steps in own)
    taken = [said for who, said, _ in rows if who == "ai" and phrases.understand(said, web.timely)]
    print(f"On this PC: {right} of {len(own)} right. Taken from the planner by mistake: {len(taken)}")
    for said, wanted, steps in own:
        if not steps or not fits(steps, wanted):
            print("  WRONG", said, "->", steps, "wanted", wanted)
    for said in taken:
        print("  TAKEN", said)
    if not options.model:
        return
    url = providers.endpoint("groq")
    key = providers.get_key("groq", url)
    asked = [(said, wanted) for who, said, wanted in rows if who == "ai" and re.search(options.only, said, re.I)][options.skip:options.skip + options.most]
    good, times = 0, []
    for index, (said, wanted) in enumerate(asked):
        started = time.monotonic()
        messages = [{"role": "system", "content": brain.SYSTEM + "\n" + brain.today() + f"\nWrite reply in {brain.language(said)}."}, {"role": "user", "content": said}]
        try:
            plan, trouble = brain._ask(options.model, url, key, messages, options.model.startswith("openai/")), ""
        except ValueError as error:
            plan, trouble = None, str(error)
        took = time.monotonic() - started
        steps = plan["steps"] if plan else None
        if plan and not steps and web.timely(said) and not plan["reply"].rstrip().endswith("?"):
            steps = [{"do": "look_up", "target": said, "value": ""}]  # as app.py does
        tamil = wanted == "answer in Tamil"
        ok = plan is not None and fits(steps, "answer" if tamil else wanted)
        if ok and not steps and voices.has_tamil(plan["reply"]) != tamil:
            ok, trouble = False, "answer in the wrong language"
        if plan is None and not trouble:
            trouble = "no usable plan"
        good += ok
        if plan:
            times.append(took)
        got = " + ".join(f"{step['do']}:{step['target']}" for step in steps or []) or "answer"
        print(f"{'ok   ' if ok else 'WRONG'} {took:4.1f}s {said} -> {trouble or got}" + ("" if ok else f"   (wanted {wanted})")
              + (f" | {plan['reply'][:110]!r}" if plan and (not ok or not steps) else ""), flush=True)
        if index + 1 < len(asked):
            time.sleep(max(0, options.pause - took))
    if times:
        print(f"{options.model}: {good} of {len(asked)} right, {sorted(times)[len(times) // 2]:.1f} s median, {max(times):.1f} s longest")


if __name__ == "__main__":
    main()
