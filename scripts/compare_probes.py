"""EA-014. Offline by default. Reverification never creates a provider client."""

import argparse
import json
from pathlib import Path

from evals.edge_clips import artifact
from evals.probe_benchmark import Baseline, Bench, first_probe_ceiling, fixed_pairs, result, summary
from evals.probe_fixtures import CASES, LIMIT, NOW, SAMPLES
from evals.probe_protocol import PROFILES, ProbeCloud, Replay, Turn, approval, disclosure
from evals.probe_view import render
from nav2_triage.adapters.experiments.local import LocalTiming
from scripts.compare_edge import directory, encode


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
        raise ValueError("Invalid replay input")
    return json.loads(path.read_bytes())


def campaign(bench, folder, provider, clients):
    rows = []
    for index in range(len(CASES)):
        path = folder / f"{provider}-{index + 1}.json"
        if clients is None:
            raw = read(path)
            if not isinstance(raw, list) or not 1 <= len(raw) <= 3:
                raise ValueError("Invalid turn count")
            model = Replay(provider, index, [Turn.model_validate(t) for t in raw])
        else:
            model = clients[index]
        row = result(bench, index, model)
        artifact(path, encode([t.model_dump(mode="json") for t in model.turns]), clients is None)
        if clients is None and (
            model.consumed != len(model.turns)
            or row["attempts"] != model.consumed
            or row["reason"] == "model_error"
        ):
            raise ValueError("Incomplete replay")
        rows.append(row)
        if not row["usage_known"] or row["reason"] in (
            "reservation_exceeded",
            "model_refusal",
            "cancelled",
        ):
            break
    return rows


def run(folder, *, live=(), verify=False):
    if verify and live:
        raise ValueError("Verification must be offline")
    clients = {}
    for provider, pin in live:
        if provider not in PROFILES or provider in clients or approval(provider) != pin:
            raise ValueError("Invalid or duplicate provider approval")
        clients[provider] = [ProbeCloud(provider, i, pin) for i in range(len(CASES))]
    directory(folder, verify)
    path = folder / "providers.json"
    providers = read(path) if verify else list(clients)
    if (
        not isinstance(providers, list)
        or not all(isinstance(k, str) and k in PROFILES for k in providers)
        or len(set(providers)) != len(providers)
    ):
        raise ValueError("Invalid provider list")
    artifact(path, encode(providers), verify)
    bench = Bench(LocalTiming())
    oracle = [bench.oracle(i) for i in range(len(CASES))]
    plans = {}
    for policy in ("fixed", "ast"):
        rows = [result(bench, i, Baseline(case.code, policy)) for i, case in enumerate(CASES)]
        if any(r["status"] != "completed" for r in rows):
            raise ValueError("Baseline did not finish")
        plans[policy] = dict(rows=rows, summary=summary(rows))
    for provider in providers:
        rows = campaign(bench, folder, provider, clients.get(provider))
        plans[provider] = dict(rows=rows, summary=summary(rows), approval=approval(provider))
    report = dict(
        protocol="blind_probe_v1",
        now_ms=NOW,
        timeout_ms=LIMIT,
        samples={k: v._asdict() for k, v in SAMPLES.items()},
        cases=oracle,
        fixed_pairs=fixed_pairs(),
        deterministic_first_ceiling=first_probe_ceiling(),
        strategies=plans,
    )
    artifact(folder / "comparison.json", encode(report), verify)
    artifact(folder / "index.html", render(report), verify)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", choices=PROFILES)
    mode.add_argument("--live", nargs=2, metavar=("PROVIDER", "APPROVAL"), action="append")
    mode.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.preview:
        print(encode(dict(**disclosure(args.preview), approval=approval(args.preview))).decode())
        return 0
    if not args.output:
        parser.error("--output required")
    try:
        report = run(args.output, live=args.live or (), verify=args.verify)
    except (ValueError, OSError, RecursionError):
        parser.error("Invalid approval, local key, output directory or experiment evidence")
    failed = False
    for name, plan in report["strategies"].items():
        print(name, plan["summary"])
        failed |= plan["summary"]["completed"] != len(CASES)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
