"""Local two-stage decisions. No source index, hidden line or patch label is available here."""

import math
import re
from collections import Counter

from evals.nav2_search import terms


def _weights(symptom, documents, enhanced):
    query = set(terms(symptom))
    if not enhanced:
        return dict.fromkeys(query, 1.0)
    df = Counter(token for doc in documents for token in query & doc)
    return {w: math.log((1 + len(documents)) / (1 + df[w])) + 0.25 for w in query}


def _score(words, weights):
    return sum(weights.get(w, 0) for w in sorted(words))


def select_files(symptom, catalog, *, enhanced):
    """Both policies can read only paths and the same abbreviated symbols as the model."""
    docs = {key: set(terms(" ".join([path, *symbols]))) for key, (path, symbols) in catalog.items()}
    weights = _weights(symptom, list(docs.values()), enhanced)
    selected = []
    seen = set()

    def rank(key):
        words = docs[key]
        value = _score(words, weights)
        if enhanced:
            value += 0.5 * _score(words - seen, weights)
        return -round(value, 8), key

    for _ in range(2):
        choice = min(docs.keys() - set(selected), key=rank)
        selected.append(choice)
        seen.update(docs[choice])
    return tuple(selected)


def locate(symptom, windows, *, enhanced):
    """Do not carry context across omitted blocks or use full-corpus term frequencies."""
    visible = {}
    for window in windows:
        for line, text in enumerate(window.lines, window.start):
            code = text.split("//", 1)[0].strip()
            if code.startswith(("#", "/*", "*")) or not window.contains(window.file, line):
                continue
            visible[window.file, line] = (code, set(terms(code)))
    weights = _weights(symptom, [words for _, words in visible.values()], enhanced)
    scores = []
    for (file, line), (code, words) in visible.items():
        score = _score(words, weights)
        if enhanced:
            nearby = set()
            for pos in range(line - 4, line + 5):
                if (file, pos) in visible:
                    nearby.update(visible[file, pos][1])
            score += 0.65 * _score(nearby, weights)
            if re.search(r"<=|>=|==|!=| [<>] ", code):
                score *= 1.25
        if score:
            scores.append((-round(score, 8), file, line))
    return min(scores)[1:] if scores else None
