"""Frozen synthetic traces and read-only user captures. Snippets are data, never imports."""

import ast
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath

from evals.stamp_cases import Probe, external
from nav2_triage.adapters.storage.git_project import LocalGit
from nav2_triage.application.project_diff import validate_project_path
from nav2_triage.application.stop_inquiry import digest
from nav2_triage.diagnostics.stamp_expression import inputs
from nav2_triage.domain.collector import fingerprint

BRIDGE = """from .codec import convert as adjust


def publish(stamp, arrival, prev, first):
    return adjust(prev, stamp)"""
CAP = """from .codec import convert as adjust


def publish(stamp, arrival, prev, first):
    return adjust(arrival, stamp)"""
CLOCK = """from .codec import convert as adjust


def publish(stamp, arrival, prev, first):
    return adjust(first, stamp)"""
PASS = """from .codec import convert as adjust


def publish(stamp, arrival, prev, first):
    lag = adjust(arrival, stamp)
    return stamp"""
MIDPOINT = """def convert(begin, end):
    width = end - begin
    return begin + width // 2"""
FLOOR = """def convert(now, sampled):
    limit = 80000000
    return max(sampled, now - limit)"""
EPOCH = """def convert(anchor, capture):
    scale = 1000000000
    seconds, _ = divmod(anchor, scale)
    _, fraction = divmod(capture, scale)
    return seconds * scale + fraction"""
METRIC = """def convert(now, sampled):
    return max(0, now - sampled)"""

# Columns in ms: first, previous, last, arrival. Frozen output columns below in ns.
ROWS = (
    (1210, 1350, 1580, 1610),
    (2010, 2180, 2290, 2530),
    (2940, 2980, 3050, 3090),
    (3110, 3200, 3691, 3771),
    (4160, 4870, 5030, 5111),
    (5070, 5370, 5550, 6210),
    (6990, 7010, 7210, 7240),
    (7961, 8010, 8010, 8090),
)
MID = (
    1465000000,
    2235000000,
    3015000000,
    3445500000,
    4950000000,
    5460000000,
    7110000000,
    8010000000,
)
CAPPED = (
    1580000000,
    2450000000,
    3050000000,
    3691000000,
    5031000000,
    6130000000,
    7210000000,
    8010000000,
)
SPLICED = (
    1580000000,
    2290000000,
    2050000000,
    3691000000,
    4030000000,
    5550000000,
    6210000000,
    7010000000,
)
RAW = (
    1580000000,
    2290000000,
    3050000000,
    3691000000,
    5030000000,
    5550000000,
    7210000000,
    8010000000,
)


@dataclass(frozen=True)
class Case:
    label: str
    files: dict[str, str]
    paths: dict[str, str]
    probes: tuple[Probe, ...]
    binding: dict
    target: tuple[str, int] | None
    split: int = 3

    def visible(self):
        return dict(
            files={
                key: "\n".join(f"{i} {line}" for i, line in enumerate(src.splitlines(), 1))
                for key, src in self.files.items()
            },
            observations=[
                dict(**inputs(p.frames), published=int(p.published_ns))
                for p in self.probes[: self.split]
            ],
        )

    def identity(self):
        return digest(
            self.binding, self.files, self.paths, [fingerprint(p) for p in self.probes], self.split
        )


def examples():
    fixtures = [
        ("midpoint", BRIDGE, MIDPOINT, MID, ("helper", 3)),
        ("age_cap", CAP, FLOOR, CAPPED, ("helper", 3)),
        ("epoch_mix", CLOCK, EPOCH, SPLICED, ("helper", 5)),
        ("telemetry", PASS, METRIC, RAW, ("entry", 6)),
        ("contradiction", CAP, FLOOR, CAPPED[:3] + RAW[3:], None),
    ]
    cases = []
    for label, entry, helper, outputs, target in fixtures:
        probes = []
        for i, ((first, prev, stamp, arrival), out) in enumerate(zip(ROWS, outputs, strict=True)):
            frames = tuple(
                (str(a * 1000000), str(s * 1000000))
                for a, s in ((first, first), (prev, prev), (arrival, stamp))
            )
            probes.append(
                Probe(
                    frames=frames,
                    published_ns=str(out),
                    evidence_sha256=digest("synthetic/v1", label, i, frames, out),
                )
            )
        cases.append(
            Case(
                label,
                dict(entry=entry, helper=helper),
                dict(entry="bridge.py", helper="codec.py"),
                tuple(probes),
                dict(origin="synthetic"),
                target,
            )
        )
    return cases


def local(observations, repository, helper):
    panel = external(observations, repository)
    paths = {"entry": panel.binding["entry"]}
    if helper:
        validate_project_path(helper, {".py"})
        if (
            helper == paths["entry"]
            or PurePosixPath(helper).parent != PurePosixPath(paths["entry"]).parent
        ):
            raise ValueError("Select one different sibling module")
        paths["helper"] = helper
    commit = panel.binding["commit"]
    rev = LocalGit().snapshot(repository, commit, tuple(paths.values()))
    if (
        rev.commit != commit
        or set(rev.files) != set(paths.values())
        or sha256(rev.files[paths["entry"]]).hexdigest() != panel.binding["entry_sha256"]
    ):
        raise ValueError("Selected modules do not match Git snapshot")
    sources = {}
    for alias, path in paths.items():
        if len(rev.files[path]) > 65536:
            raise ValueError("Source exceeds 64 KiB")
        text = rev.files[path].decode("utf-8-sig")
        if len(text.splitlines()) > 1500:
            raise ValueError("Too many source lines")
        sources[alias] = text
    if len(panel.probes) < 5:
        raise ValueError("Supply three visible and at least two reserved sequences")
    return Case("local", sources, paths, panel.probes, panel.binding, None)


def parse_source(src):
    try:
        tree = ast.parse(src)
    except (SyntaxError, RecursionError, OverflowError) as exc:
        raise ValueError("Invalid source") from exc
    if sum(1 for _ in ast.walk(tree)) > 8000:
        raise ValueError("Source exceeds syntax budget")
    return tree
