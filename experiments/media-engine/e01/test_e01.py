"""Usage: python -B test_e01.py sources.json B1.jsonl project.json"""

import sys

from render import render

if __name__ == "__main__":
    frames = render(*sys.argv[1:])
    assert len(frames) == 300
    order = "".join(source for source, n in frames if n == 0)
    assert order in ("ajgdhi", "ajfdhi")
    assert all(source not in "bce" for source, _ in frames)
    assert sum(source in "fg" for source, _ in frames) == 50
    assert sum(source == "d" for source, _ in frames) == 50
    print("E01 verified", order)
