"""Score only after decisions. Exact changed lines and ±3 neighborhoods are distinct."""

from evals.nav2_agent import Location, Pair
from evals.nav2_probes import illustrate
from evals.nav2_search import INCIDENTS

# Parent revision -> public fix, path, old-side lines. For pure insertions anchor
# at the last executable line before the insertion. No test code is in the corpus.
KEY = {
    "42d0bbd026f84fb6447982f4448ea5c51f6fdebb": (
        "017de6c22471a77bd366817493597a37963a3c85",
        "include/nav2_collision_monitor/types.hpp",
        (30, 31),
        "原地旋转时的减速选择",
    ),
    "f3a041a7d7081ab35d6c4fcd208d0949829a77e1": (
        "bd47a9415537c273be75c5fe7b105e59c354c429",
        "src/collision_detector_node.cpp",
        (317,),
        "检测点数恰好达到阈值",
    ),
    "94062abd3ade251fe61b69deec069336368773db": (
        "3fc1600c51469a1d9659f1fa29815fdad6084b8a",
        "src/pointcloud.cpp",
        (126,),
        "传感器安装高度影响点云筛选",
    ),
}


def measure_location(search, target, anchors, pair, windows, choice):
    i, line = choice or (None, None)
    path = search.paths[i] if i is not None else None
    delta = min(abs(line - n) for n in anchors) if path == target else None
    return dict(
        files=[search.paths[k] for k in pair],
        shown_lines=sum(len(w.lines) for w in windows),
        retrieved=search.paths.index(target) in pair,
        visible=any(w.contains(search.paths.index(target), n) for n in anchors for w in windows),
        file=path,
        line=line,
        excerpt=search.lines[i][line - 1].strip() if path else None,
        correct_file=path == target,
        exact=delta == 0,
        nearby=delta is not None and delta <= 3,
    )


def score(search, rev, turns):
    fix, target, anchors, title = KEY[rev]
    methods = {}

    def measure(name, pair, windows, choice):
        methods[name] = measure_location(search, target, anchors, pair, windows, choice)

    pair = search.choose()
    windows = search.inspect(pair)
    measure("search", pair, windows, search.locate(pair, windows))
    proposal = None
    if turns is not None:
        selected = turns[0].action if turns else None
        loc = turns[1].action if len(turns) == 2 else None
        pair = (selected.first, selected.second) if isinstance(selected, Pair) else ()
        windows = search.inspect(pair) if pair else []
        measure("agent_search", pair, windows, search.locate(pair, windows) if pair else None)
        choice = None
        if isinstance(loc, Location):
            proposal = dict(mechanism=loc.mechanism, probe=loc.probe)
            choice = (loc.file, loc.line)
        measure("agent", pair, windows, choice)
    return dict(
        title=title,
        symptom=search.symptom,
        request_pin=search.pin,
        revision=rev,
        fix=fix,
        target=target,
        anchors=list(anchors),
        candidate_files=len(search.paths),
        candidate_lines=sum(map(len, search.lines)),
        methods=methods,
        proposal=proposal,
        illustration=illustrate(rev),
        status=[t.status for t in turns] if turns is not None else None,
    )


def evaluate(items, turns=None):
    cases = [
        score(search, rev, None if turns is None else [t for j, t in turns if i == j])
        for i, (search, rev) in enumerate(zip(items, INCIDENTS, strict=True))
    ]
    metrics = ("retrieved", "visible", "correct_file", "nearby", "exact")
    summary = {
        name: {m: sum(c["methods"][name][m] for c in cases) for m in metrics}
        for name in cases[0]["methods"]
    }
    return dict(
        protocol="nav2-location/v1",
        summary=summary,
        cases=cases,
        requests=len(turns or []),
        cost_microcny=sum(t.usage.cost_microcny for _, t in turns or [] if t.usage),
        metering_complete=all(t.usage is not None for _, t in turns or []),
        runtime_verified=False,
    )
