"""Terminal test. `python cli.py` to chat, or `python cli.py questions.txt` to run one question per line."""
import sys

import agent


def ask(history, q):
    history.append({"role": "user", "content": q})
    answer, calls, _, _ = agent.reply(history)
    history.append({"role": "assistant", "content": answer})
    for c in calls:
        print("   lookup:", c)
    print("Assistant:", answer, "\n")


if len(sys.argv) > 1:
    for line in open(sys.argv[1], encoding="utf-8"):
        if line.strip():
            print("Q:", line.strip())
            ask([], line.strip())  # each question is a fresh conversation
else:
    history = []
    while True:
        try:
            ask(history, input("You: "))
        except (EOFError, KeyboardInterrupt):
            break
