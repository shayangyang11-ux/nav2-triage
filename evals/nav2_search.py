"""Read-only candidate search. Inputs contain neither patches nor expected locations."""

import math
import re
from collections import Counter
from dataclasses import dataclass

from nav2_triage.application.stop_inquiry import digest

# Operator-style symptoms, written for this benchmark. No PR titles or patch ids.
INCIDENTS = {
    "42d0bbd026f84fb6447982f4448ea5c51f6fdebb": (
        "When the robot rotates in place near an obstacle, slowdown sometimes fails to "
        "select the safer velocity. Linear x and y are zero. Commands with different "
        "angular speeds seem to tie. With forward motion slowdown works."
    ),
    "f3a041a7d7081ab35d6c4fcd208d0949829a77e1": (
        "The collision detector publishes a negative detection for a polygon with "
        "exactly the configured minimum number of points inside. With one extra point "
        "the same region is reported occupied. Check the state output."
    ),
    "94062abd3ade251fe61b69deec069336368773db": (
        "Raising the point cloud sensor changes which obstacles pass the min and max "
        "height filter even when their positions in the base frame are unchanged. "
        "Horizontal coordinates look right. The sensor uses its ordinary z field."
    ),
}
STOP = set("the and with from are when for of to in or an as on it one their its is a".split())


def terms(text):
    words = re.findall(r"[a-z]+", re.sub("([a-z])([A-Z])", r"\1 \2", text).lower())
    for word in words:
        if word in STOP:
            continue
        if len(word) > 4 and word.endswith("s"):
            word = word[:-1]
        yield {"minimum": "min", "maximum": "max"}.get(word, word)


def symbols(source):
    pattern = r"\b(?:struct|class)\s+(\w+)|\b(?:\w+::)(\w+)\s*\(|\b(operator[<*>+=-]+)"
    found = []
    for line in source.splitlines():
        if line.lstrip().startswith(("//", "*", "#")):
            continue
        if m := re.search(pattern, line):
            name = m[m.lastindex]
            if name not in found:
                found.append(name)
    return found[:16]


@dataclass(frozen=True)
class Window:
    file: int
    start: int
    lines: tuple[str, ...]

    def show(self):
        return "\n".join(f"{i} {text}" for i, text in enumerate(self.lines, self.start))

    def contains(self, file, line):
        if self.file != file or not self.start <= line < self.start + len(self.lines):
            return False
        return bool(re.search(r"[A-Za-z0-9]", self.lines[line - self.start].split("//")[0]))


class Search:
    """Document-frequency weighting, executable-line ranking and a two-file read budget."""

    def __init__(self, symptom, files):
        self.symptom = symptom
        self.paths = sorted(files)
        self.catalog = {i: [p, symbols(files[p])] for i, p in enumerate(self.paths)}
        self.pin = digest(symptom, files)
        self.lines = [files[p].splitlines() for p in self.paths]
        query = set(terms(symptom))
        df = Counter(w for p in self.paths for w in query.intersection(terms(files[p])))
        self.weights = {w: math.log((1 + len(files)) / (1 + df[w])) + 0.25 for w in query}
        self.ranks = [self._rank(i) for i in self.catalog]

    def _rank(self, i):
        lines = self.lines[i]
        tokens = [set(terms(s.split("//")[0])) for s in lines]

        def score(words):
            return sum(self.weights.get(word, 0) for word in sorted(words))

        rows = []
        for j, text in enumerate(lines):
            code = text.split("//")[0].strip()
            if not tokens[j] or code.startswith(("#", "*", "/*")):
                continue
            nearby = set().union(*tokens[max(0, j - 4) : j + 5])
            weight = score(tokens[j]) + 0.65 * score(nearby)
            if re.search(r"<=|>=|==|!=| [<>] ", code):
                weight *= 1.25
            rows.append((round(weight, 6), j + 1))
        return sorted(rows, key=lambda item: (-item[0], item[1]))

    def choose(self):
        return sorted(
            (i for i, rank in enumerate(self.ranks) if rank),
            key=lambda i: (-self.ranks[i][0][0], i),
        )[:2]

    def inspect(self, pair):
        if (
            len(pair) != 2
            or len(set(pair)) != 2
            or any(type(i) is not int or i not in self.catalog for i in pair)
        ):
            raise ValueError("Expected two distinct public file ids")
        candidates = []
        for i in sorted(pair):
            lines = self.lines[i]
            blocks = list(range(0, len(lines), 24))
            priority = {}
            for weight, line in self.ranks[i]:
                priority.setdefault((line - 1) // 24, weight)
            blocks.sort(key=lambda start: -priority.get(start // 24, 0))
            candidates.append([Window(i, s + 1, tuple(lines[s : s + 24])) for s in blocks])
        selected = []
        remaining = 25500
        for turn in range(max(map(len, candidates))):
            for windows in candidates:
                if turn < len(windows):
                    w = windows[turn]
                    size = len(w.show().encode()) + 48
                    if size <= remaining:
                        remaining -= size
                        selected.append(w)
        return sorted(selected, key=lambda w: (w.file, w.start))

    def locate(self, pair, windows):
        choices = [
            (weight, i, line)
            for i in pair
            for weight, line in self.ranks[i]
            if any(w.contains(i, line) for w in windows)
        ]
        _, i, line = max(choices, key=lambda item: (item[0], -item[1], -item[2]))
        return i, line

    def view(self, windows):
        return {
            self.paths[i]: "\n".join(w.show() for w in windows if w.file == i)
            for i in sorted({w.file for w in windows})
        }
