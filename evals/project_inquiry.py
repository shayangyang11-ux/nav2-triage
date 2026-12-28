"""EA-015. Compare an evidence-directed investigation with direct structural checks."""

from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Revision
from nav2_triage.application.publisher_flow import inspect_module
from nav2_triage.application.source_index import index_snapshot
from nav2_triage.application.stop_inquiry import digest
from nav2_triage.domain.collector import fingerprint
from nav2_triage.harness.events import Limits
from nav2_triage.harness.loop import Run
from nav2_triage.harness.policy import Registry, Tool
from nav2_triage.harness.protocol import (
    Citation,
    Collect,
    Fact,
    Inspect,
    Rejection,
    Result,
    Scope,
    ToolSpec,
)


@dataclass
class Snapshot:
    """No repeated Git process for the comparison, verifier or replay within one run."""

    reader: object
    root: Path
    commit: str
    files: dict = field(default_factory=dict)

    def snapshot(self, root, ref, paths):
        if root != self.root or ref != self.commit or len(paths) != 1:
            raise InputError("source_snapshot", "Unexpected cross-project request")
        name = paths[0]
        if name not in self.files:
            rev = self.reader.snapshot(root, ref, paths)
            if rev.commit != ref or not set(rev.files) <= {name}:
                raise InputError("source_snapshot", "Missing or changed source")
            self.files[name] = rev.files.get(name)
        return Revision(ref, {name: self.files[name]} if self.files[name] is not None else {})


def measurements(context):
    baseline = context.trace.parameters.baseline
    scans = [e for e in context.evidence.evidence if e.role == "observation" and e.phase == "event"]
    pair = next(
        (
            (a, b)
            for a, b in pairwise(scans)
            if a.sample.header_ns is not None
            and a.evidence_id in baseline.observation.evidence_ids
            and b.evidence_id in baseline.observation.evidence_ids
            and a.sample.header_ns == b.sample.header_ns
            and int(a.sample.log_ns) < int(b.sample.log_ns)
            and a.sample.channel_id == b.sample.channel_id
            and a.topic == b.topic
        ),
        None,
    )
    usable = bool(
        baseline.review.status == "consistent"
        and baseline.review.selected_source
        and baseline.observation.state == "stale"
        and baseline.observation.scan_age_ns is not None
    )
    return dict(
        topic=pair[0].topic if pair else scans[0].topic if scans else None,
        state=baseline.observation.state,
        age_ns=baseline.observation.scan_age_ns,
        timeout_ns=baseline.review.timeout_ns,
        ids=list(baseline.observation.evidence_ids),
        pair=[
            dict(log_ns=e.sample.log_ns, stamp_ns=e.sample.header_ns, id=e.evidence_id)
            for e in pair or ()
        ],
        signal="repeated_stale" if usable and pair else "insufficient",
    )


def configuration(trace, runtime):
    diff = trace.parameters
    source = diff.baseline.review.selected_source
    key = f"source.{source}.timeout_ns"
    row = next((r for r in trace.resolutions if r.field == key), None)
    bound = bool(
        row
        and source
        and source == diff.candidate.review.selected_source
        and diff.candidate.review.status == "consistent"
        and diff.candidate.observation.scan_age_ns == diff.baseline.observation.scan_age_ns
        and diff.baseline.observation.scan_age_ns is not None
    )
    origin = []
    if row:
        for d in row.definitions:
            layer = trace.inputs.layers[d.layer - 1]
            origin.append(
                dict(
                    file=layer.file,
                    line=d.line,
                    literal=d.literal,
                    launch_line=layer.launch_line,
                    sha256=layer.sha256,
                )
            )
    check = None
    if runtime:
        observed = next((r.observed for r in runtime.rows if r.field == key), None)
        check = dict(
            sha256=runtime.sample_sha256,
            timing=runtime.timing,
            commit=runtime.commit_declaration,
            version=runtime.version_declaration,
            observed_ns=observed,
        )
    masking = bool(
        bound
        and diff.baseline.observation.state == "stale"
        and diff.candidate.observation.state == "fresh"
        and row.result.value == diff.candidate.review.timeout_ns
        and int(row.result.value or 0) > int(diff.baseline.review.timeout_ns or 0)
    )
    return dict(
        file=trace.inputs.launch,
        sha256=trace.inputs.launch_sha256,
        source=source,
        key=row.key if row else None,
        definitions=origin,
        timeout_ns=row.result.value if row else None,
        candidate_state=diff.candidate.observation.state,
        impact=diff.impact,
        masking=masking,
        comparable=bound,
        readback=check,
    )


def observation(**facts):
    return tuple(Fact(name=k, value=str(v)) for k, v in facts.items())


def plan(receipts):
    """Local policy sees only normalized observations, never labels, paths or raw source."""
    known = {r.tool: r.result for r in receipts}
    if "recording" not in known:
        return "recording", None
    if "launch" not in known:
        return "launch", None
    if known["launch"].get("readback") == "yes" and "runtime" not in known:
        return "runtime", None
    if "runtime" in known and "conflict" in (
        known["runtime"].get("commit"),
        known["runtime"].get("version"),
    ):
        return None, "confirm_deployment"
    if known["recording"].get("signal") != "repeated_stale":
        return None, "collect_scan_history"
    for name in ("entry", "helper", "delegate"):
        if name not in known:
            return name, None
        finding = known[name].get("finding")
        if finding == "frame_cache":
            return None, "pair_input_output"
        if finding == "passthrough":
            return None, "inspect_upstream"
        if finding != "follow":
            break
    return None, "resolve_source"


class ProjectPlanner(ScriptedModel):
    model_id = "local_project_inquiry_v1"

    def select(self, context):
        tool, need = plan(context.receipts)
        if tool:
            return Inspect(kind="inspect", tool=tool, arguments=context.scope)
        return Collect(
            kind="collect",
            need=need,
            citations=tuple(
                Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids)
                for r in context.receipts
            ),
        )


def investigate(context, runtime, project, root, paths, entry, model=None):
    trace = context.trace
    commit = trace.inputs.commit
    scan = measurements(context)
    config = configuration(trace, runtime)
    conflict = runtime is not None and "conflict" in (
        runtime.commit_declaration,
        runtime.version_declaration,
    )
    snapshot = Snapshot(project, root, commit)
    scope = Scope(
        recording_id=digest(
            "project-inquiry/v1",
            context.evidence.input_sha256,
            fingerprint(trace.inputs),
            config,
            paths,
            entry,
        ),
        start_ns=context.manifest.window.start_ns,
        end_ns=context.manifest.window.end_ns,
    )
    cache = {}
    chain = []
    source_names = ("entry", "helper", "delegate")

    def module(previous):
        if not previous:
            name, symbol = entry, ""
        else:
            name, symbol = previous[-1].next_module, previous[-1].next_symbol
        return inspect_module(
            snapshot,
            root,
            commit,
            paths,
            scan["topic"],
            name,
            symbol,
            tuple(h.module for h in previous),
        )

    def read(name):
        if name in cache:
            return cache[name]
        if name == "recording":
            facts = observation(
                signal=scan["signal"], state=scan["state"], age_ns=scan["age_ns"] or "unknown"
            )
            anchor = digest(scope.recording_id, scan)
        elif name == "launch":
            facts = observation(
                readback="yes" if runtime else "no",
                comparison="masking"
                if config["masking"]
                else "other"
                if config["comparable"]
                else "unknown",
            )
            anchor = fingerprint(trace)
        elif name == "runtime":
            facts = observation(
                commit=runtime.commit_declaration,
                timing=runtime.timing,
                version=runtime.version_declaration,
            )
            anchor = runtime.sample_sha256
        else:
            if (
                len(chain) != source_names.index(name)
                or (chain and chain[-1].finding != "follow")
                or scan["signal"] != "repeated_stale"
            ):
                raise ValueError("No authorized data-flow edge")
            hop = module(chain)
            facts = observation(finding=hop.finding, line=hop.line or 0)
            anchor = digest(scope.recording_id, fingerprint(hop))
            chain.append(hop)
        cache[name] = Result(status="ok", facts=facts, evidence_ids=(anchor,))
        return cache[name]

    def allowed(name, prior):
        seen = {r.tool for r in prior}
        if name in seen:
            return False
        if name == "runtime":
            return runtime is not None
        if name not in source_names:
            return True
        if conflict or "launch" not in seen or (runtime and "runtime" not in seen):
            return False
        if not any(
            r.tool == "recording" and r.result.get("signal") == "repeated_stale" for r in prior
        ):
            return False
        depth = source_names.index(name)
        return depth == 0 or any(
            r.tool == source_names[depth - 1] and r.result.get("finding") == "follow" for r in prior
        )

    def verify(action, receipts):
        # Derive the minimum evidence set independently of the planner, from pinned bytes.
        needed = {"recording", "launch"}
        if runtime:
            needed.add("runtime")
        expected = []
        if not conflict and scan["signal"] == "repeated_stale":
            for name in source_names:
                needed.add(name)
                if name not in cache:
                    return Rejection(code="missing_source")
                expected.append(module(expected))
                if expected[-1].finding != "follow":
                    break
        if (
            chain != expected
            or {r.tool for r in receipts} != needed
            or any(r.result != cache[r.tool] for r in receipts)
        ):
            return Rejection(code="missing_evidence")
        finding = expected[-1].finding if expected else None
        need = {
            "frame_cache": "pair_input_output",
            "passthrough": "inspect_upstream",
            None: "collect_scan_history",
        }.get(finding, "resolve_source")
        if conflict:
            need = "confirm_deployment"
        if not isinstance(action, Collect) or action.need != need:
            return Rejection(code="unsupported_attribution")
        return need, sum(h.sha256 is not None for h in expected)

    def tool(name):
        return Tool(ToolSpec(name=name), lambda _: read(name))

    registry = Registry(
        tuple(tool(n) for n in ("recording", "launch", "runtime", *source_names)), eligible=allowed
    )
    run, verified = Run(
        run_id=scope.recording_id[:32],
        scope=scope,
        model=model or ProjectPlanner(),
        registry=registry,
        limits=Limits(steps=8, tools=6, wall_ms=60000),
        allow=lambda name, s: s == scope,
        verify=verify,
    ).run()
    if not verified:
        raise InputError("project_inquiry", "No verified result: " + run.reason)
    rule_need, rule_reads = verified
    local = "not_inspected"
    if chain and chain[0].sha256:
        try:
            local = index_snapshot(
                snapshot.snapshot(root, commit, (paths[entry],)), scan["topic"]
            ).finding
        except InputError as exc:
            if exc.code not in ("source_parse", "source_budget"):
                raise
            local = exc.code
    return dict(
        schema_version="project-inquiry/v1",
        scope="static_hypothesis_only",
        commit=commit,
        incident=trace.parameters.incident_id,
        recording_sha256=trace.parameters.recording_sha256,
        scan=scan,
        configuration=config,
        entry=entry,
        allowed_modules=paths,
        chain=[h.model_dump() for h in chain],
        next_check=run.accepted.need,
        structural_rule=dict(next_check=rule_need, files=rule_reads),
        single_file=local,
        files_read=sum(v is not None for v in snapshot.files.values()),
        strategy=run.model_id,
        accepted=run.accepted.model_dump(mode="json"),
        receipts=[
            dict(tool=r.tool, call_id=r.call_id, result=r.result.model_dump(mode="json"))
            for r in run.receipts
        ],
        rejected=run.metrics.rejected,
    )
