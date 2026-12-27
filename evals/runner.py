"""Run both local paths on the same immutable inputs. Never connect to a provider."""

import json
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from time import perf_counter_ns

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.application.comparison import read_report
from nav2_triage.application.diagnose import diagnose_incident
from nav2_triage.application.investigate import Investigator
from nav2_triage.application.preflight import preflight
from nav2_triage.application.report import Report, build_report
from nav2_triage.interfaces.report import render_report

from .configuration import check_configurations
from .corpus import generate
from .followups import check_followups
from .planning import check_planning
from .runtime import compare_runtime
from .scoring import TARGETS, score, summarize
from .transforms import check_transforms


def _report_row(key: str, report: Report) -> dict:
    run = report.investigation
    trace = run.trace
    metrics = trace.metrics
    calls = {r.call_id for r in trace.receipts if r.result.evidence_ids and not r.cached_from}
    first = next(
        (e.elapsed_ms for e in trace.events if e.kind == "receipt" and e.call_id in calls), None
    )
    row = score(key, run.decision if trace.status == "completed" else None)
    row.update(
        status=trace.status,
        terminal=trace.reason,
        run_id=trace.run_id,
        input_sha256=run.input_sha256,
        rules=run.rules.version,
        model=trace.model_id,
        first_evidence_ms=first,
        harness_ms=metrics.elapsed_ms,
        attempts=metrics.attempts,
        rejected=metrics.rejected,
        executions=metrics.executions,
        fallback=report.rule_fallback is not None,
    )
    if report.cloud:
        row.update(
            input_tokens=metrics.usage.input_tokens,
            output_tokens=metrics.usage.output_tokens,
            microcny=metrics.usage.cost_microcny if metrics.usage_known else None,
        )
    return row


def _save(folder: Path, key: str, report: Report) -> dict:
    row = _report_row(key, report)
    (folder / f"{key}.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    (folder / f"{key}.html").write_text(render_report(report), encoding="utf-8")
    return row


def _local(folder: Path, key: str, manifest: Path, *, agent: bool) -> dict:
    start = perf_counter_ns()
    try:
        if agent:
            result = build_report(manifest, Investigator(McapReader(), ScriptedModel()))
            elapsed = perf_counter_ns() - start
            row = _save(folder, key, result)
        else:
            diagnosis = diagnose_incident(manifest, McapReader())
            elapsed = perf_counter_ns() - start
            row = score(key, diagnosis.decision)
            row.update(
                status="completed",
                run_id=diagnosis.run_id,
                input_sha256=diagnosis.input_sha256,
                rules=diagnosis.rules.version,
            )
            (folder / f"{key}.json").write_text(
                diagnosis.model_dump_json(indent=2), encoding="utf-8"
            )
        row["elapsed_ms"] = round(elapsed / 1e6, 3)
        return row
    except Exception as error:
        # Keep the denominator and avoid copying local paths or recording contents into the index.
        return dict(**score(key, None), status="error", terminal=type(error).__name__)


def _archives(root: Path, paths: list[Path], cases: dict[str, Path]) -> dict:
    groups = {}
    seen = set()
    for path in paths:
        report = read_report(path)
        snap = report.snapshot
        if not report.cloud or snap.run_id in seen:
            raise ValueError("Expected distinct cloud runs")
        seen.add(snap.run_id)
        key = next(
            (k for k, p in cases.items() if preflight(p, McapReader(), run_id=snap.run_id) == snap),
            None,
        )
        if key is None:
            raise ValueError("Archive snapshot is outside this corpus")
        name = "archive-" + report.cloud.disclosure.profile.provider
        rows = groups.setdefault(name, [])
        if any(
            r["case"] == key
            or r["model"] != report.investigation.trace.model_id
            or r["rules"] != report.investigation.rules.version
            for r in rows
        ):
            raise ValueError("Use one run per case with the same model and rules")
        folder = root / name
        folder.mkdir(exist_ok=True)
        rows.append(_save(folder, key, report))
    return {
        name: dict(summary=summarize(rows, archive=True), rows=rows)
        for name, rows in groups.items()
    }


def evaluate(
    root: Path,
    *,
    shifted: bool = False,
    archives: list[Path] | None = None,
    followups: bool = False,
    repeats: int = 3,
) -> dict:
    if followups and shifted:
        raise ValueError(
            "Follow-up fixtures use the original time axis. Run separately from --shifted."
        )
    root.mkdir(parents=True, exist_ok=False)
    cases = generate(root / "inputs", shifted=shifted)
    if cases.keys() != TARGETS.keys():
        raise ValueError("Coverage differs from the scoring contract")
    groups = {}
    for name in ("rules", "scripted"):
        folder = root / name
        folder.mkdir()
        rows = [_local(folder, key, path, agent=name == "scripted") for key, path in cases.items()]
        groups[name] = dict(summary=summarize(rows), rows=rows)
    if any(
        a.get("input_sha256") != b.get("input_sha256")
        for a, b in zip(groups["rules"]["rows"], groups["scripted"]["rows"], strict=True)
        if a["status"] == b["status"] == "completed"
    ):
        raise ValueError("Local inputs changed between runs")
    groups.update(_archives(root, archives or [], cases))
    result = dict(
        schema_version=1,
        package=version("nav2-triage"),
        variant="shifted" if shifted else "base",
        targets={k: asdict(v) for k, v in TARGETS.items()},
        groups=groups,
        passed=all(groups[name]["summary"]["passed"] for name in ("rules", "scripted")),
    )
    if followups:
        result["followups"] = check_followups(root)
        result["configuration"] = check_configurations(root)
        result["transforms"] = check_transforms(root)
        result["planning"] = check_planning(root)
        result["runtime"] = compare_runtime(root, repeats)
        result["passed"] = result["passed"] and result["runtime"]["passed"]
        result["passed"] = result["passed"] and all(
            r["correct"]
            for group in ("followups", "configuration", "transforms", "planning")
            for r in result[group]
        )
    (root / "results.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return result
