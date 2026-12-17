"""Local 1x fixture only. Time values are integer microseconds."""

import itertools
from dataclasses import dataclass, replace
from fractions import Fraction
from math import ceil

US = 1_000_000


def tick(us, time_base):
    return ceil(Fraction(us, US) / Fraction(time_base))


@dataclass(frozen=True)
class Clip:
    id: str
    asset: str
    begin: int
    end: int
    start: int = 0

    @property
    def stop(self):
        return self.start + self.end - self.begin


def sequence(*clips):
    result = []
    for c in clips:
        if not 0 <= c.begin < c.end or any(p.id == c.id for p in result):
            raise ValueError(c)
        result.append(replace(c, start=result[-1].stop if result else 0))
    return result


def map_span(clips, anchor, begin, end):
    if not 0 <= begin < end:
        raise ValueError((begin, end))
    if anchor is None:  # fixed project time
        return begin, end
    for c in clips:
        if c.id == anchor:
            left, right = max(begin, c.begin), min(end, c.end)
            if left < right:
                return c.start + left - c.begin, c.start + right - c.begin
    return "needs_review"


def revisions():
    a, b = Clip("a", "A", 2 * US, 7 * US), Clip("b", "B", US, 5 * US)
    before = sequence(a, b)
    after = sequence(replace(a, begin=a.begin + US), b)
    assert [r[-1].stop for r in (before, after)] == [9 * US, 8 * US]
    assert map_span(before, "b", 2 * US, 3 * US) == (6 * US, 7 * US)
    assert map_span(after, "b", 2 * US, 3 * US) == (5 * US, 6 * US)
    assert map_span(after, "a", 2 * US, 3 * US) == "needs_review"
    assert map_span(after, "a", 2 * US, 4 * US) == (0, US)
    assert map_span(after, None, US, 2 * US) == (US, 2 * US)
    assert map_span(after, "b", 5 * US, 6 * US) == "needs_review"
    split = sequence(Clip("left", "B", US, 2 * US), Clip("right", "B", 2 * US, 5 * US))
    assert [c.id for c in split if c.begin <= 2 * US < c.end] == ["right"]
    # Rounding each 50 ms piece up independently would allocate four frames.
    boundaries = [tick(t, "1/30") for t in (0, 50_000, 100_000)]
    assert [b - a for a, b in itertools.pairwise(boundaries)] == [2, 1]
    return before, after
