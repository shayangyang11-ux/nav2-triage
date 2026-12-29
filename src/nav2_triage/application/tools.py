"""Read-only D01 tools. The only authority is one immutable preflight snapshot."""

import hashlib
from dataclasses import dataclass
from functools import cached_property

from nav2_triage.application.compatibility import require_d01
from nav2_triage.application.extensions import bind_tools
from nav2_triage.diagnostics.capabilities import D01, FOLLOWUPS, plugin_for
from nav2_triage.diagnostics.configuration import effective_timeout, review_parameters, stop_zones
from nav2_triage.diagnostics.followup import inspect_followup
from nav2_triage.diagnostics.navigation import inspect_navigation
from nav2_triage.diagnostics.observation import inspect_observation
from nav2_triage.diagnostics.stamp_trace import trace_stamps
from nav2_triage.diagnostics.transforms import review_transforms
from nav2_triage.diagnostics.velocity_chain import interruption, localize, trace_velocity_chain
from nav2_triage.domain.evidence import Preflight
from nav2_triage.domain.incident import Role
from nav2_triage.domain.transforms import TransformReview
from nav2_triage.domain.verdict import Motion, Observation, Rules
from nav2_triage.harness.policy import Registry
from nav2_triage.harness.protocol import CacheScope, Fact, Receipt, Result, Scope


def eligible(name: str, receipts: tuple[Receipt, ...]) -> bool:
    if name not in FOLLOWUPS:
        return True
    done = {r.tool: r.result for r in receipts}
    if not done.keys().isdisjoint(FOLLOWUPS):
        return False
    obs = done.get("inspect_observation")
    nav = done.get("inspect_navigation")
    return bool(
        nav
        and nav.get("goal") == "executing"
        and obs
        and obs.get("monitor") == "invalid_source"
        and obs.get("configuration") not in ("missing", "conflict")
        and (name != "inspect_tf_chain" or obs.get("scan") == "fresh")
        and (name != "inspect_tf_log" or obs.get("scan") in ("fresh", "stale"))
    )


def cache_scope(rules: Rules) -> CacheScope:
    return CacheScope(
        plugin=D01.name,
        plugin_version=D01.version,
        rules_sha256=hashlib.sha256(rules.model_dump_json().encode()).hexdigest(),
    )


def recording_id(run_id: str, input_sha256: str) -> str:
    return hashlib.sha256(f"{run_id}:{input_sha256}".encode()).hexdigest()


def snapshot_scope(report: Preflight) -> Scope:
    return Scope(
        recording_id=recording_id(report.run_id, report.input_sha256),
        start_ns=report.window.start_ns,
        end_ns=report.window.end_ns,
    )


def _fact(name: str, value: str | int | None) -> Fact:
    return Fact(name=name, value="unknown" if value is None else str(value))


def _edges(ids: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*ids[:1], *ids[-1:])))


@dataclass(frozen=True)
class Checks:
    report: Preflight
    rules: Rules

    # Lifespan is one registry on a frozen snapshot. Independent replay creates a fresh one.
    @cached_property
    def _chain(self) -> tuple[Motion, ...]:
        return trace_velocity_chain(self.report, self.rules)

    @cached_property
    def _observed(self) -> Observation:
        return inspect_observation(self.report, self._anchor(), self.rules)

    def registry(self) -> Registry:
        allowed = require_d01(self.report)
        handlers = {
            "inspect_recording": self.recording,
            "inspect_clock": self.clock,
            "trace_velocity_chain": self.motion,
            "inspect_navigation": self.navigation,
            "inspect_observation": self.observation,
        }
        plugin = plugin_for(self.report)
        if plugin != D01:
            handlers.update(inspect_scan_history=self.scan_history, inspect_tf_log=self.tf_log)
        if self.report.deployment and self.report.deployment.transform_query:
            handlers.update(inspect_tf_chain=self.tf_chain)
        return bind_tools(plugin, snapshot_scope(self.report), allowed, handlers, eligible=eligible)

    def scan_history(self) -> Result:
        return self._followup(tf=False)

    def tf_log(self) -> Result:
        return self._followup(tf=True)

    def transform_review(self) -> TransformReview:
        return review_transforms(self.report, self._observed, self.rules)

    def tf_chain(self) -> Result:
        review = self.transform_review()
        # Full per-edge references stay in the verified local attachment, even for deep trees.
        return Result(
            status="ok" if review.status == "available" else "partial",
            facts=(
                _fact("tf_result", review.status),
                _fact("tf_log_lead", "yes" if review.nearby_log_id else "unknown"),
                _fact("tf_edge_count", sum(len(leg.steps) for leg in review.legs)),
                _fact("tf_evidence_count", len(review.evidence_ids)),
                _fact(
                    "tf_review_sha256",
                    hashlib.sha256(review.model_dump_json().encode()).hexdigest(),
                ),
            ),
            evidence_ids=review.evidence_ids[:16],
        )

    def _followup(self, *, tf: bool) -> Result:
        finding = inspect_followup(self.report, self._observed, self.rules, tf=tf)
        return Result(
            status="partial"
            if finding.signal in ("history_unclear", "frame_unverified", "no_matching_log")
            else "ok",
            facts=(_fact("finding", finding.signal),),
            evidence_ids=tuple(e.evidence_id for e in finding.rows),
        )

    def recording(self) -> Result:
        # No topic names, file names, goal UUIDs, free-form logs or raw polygon names.
        report = self.report
        facts = [_fact("rules", "d01_v1")]
        for b in report.bindings:
            facts.extend(
                (_fact(b.role.value, b.status), _fact(f"{b.role.value}_count", b.event_count))
            )
        return Result(status=report.status, facts=tuple(facts), evidence_ids=())

    def clock(self) -> Result:
        check = self.report.clock
        examples: dict[Role, str] = {}
        for e in self.report.evidence:
            examples.setdefault(e.role, e.evidence_id)
        flags = list(dict.fromkeys(code.split(":")[0] for code in check.blockers))
        refs: list[str] = []
        facts = [_fact("comparable", "yes" if check.comparable else "no")]
        if check.stamp_findings:
            paths = trace_stamps(self.report, self.rules).paths
            if paths:
                # Cite one complete comparison, including any missing or ambiguous endpoint.
                primary = paths[0]
                facts.extend(
                    (
                        _fact("stamp_result", primary.outcome),
                        _fact("stamp_signal", primary.signal.value),
                        _fact("stamp_checked", primary.checked_role.value),
                        _fact("stamp_trigger", primary.trigger),
                        _fact("stamp_group_count", len(paths)),
                    )
                )
                if primary.divergence:
                    facts.append(_fact("stamp_edge", primary.divergence))
                refs.extend(
                    frame.evidence_id
                    for stage in primary.stages
                    for frame in (stage.first, stage.second)
                    if frame is not None
                )
            ids = {
                (e.role.value, str(e.sample.ordinal)): e.evidence_id for e in self.report.evidence
            }
            # Use remaining slots for complete conflict pairs before routine examples.
            for f in sorted(
                check.stamp_findings,
                key=lambda x: (
                    x.axis != "log",
                    x.kind not in ("changed", "unknown"),
                    x.kind == "repeated",
                ),
            ):
                if f.kind == "repeated":
                    continue
                if f.kind == "changed" and f.axis != "log":
                    flags.append(f"{f.axis}_value_change")
                pair = [ids[f.signal, w.index] for w in (f.before, f.after) if w is not None]
                if len(set(refs + pair)) <= 16:
                    refs = list(dict.fromkeys(refs + pair))
        return Result(
            status="ok" if check.comparable else "partial",
            facts=tuple(facts),
            quality_flags=tuple(dict.fromkeys(flags)),
            evidence_ids=tuple(dict.fromkeys([*refs, *examples.values()]))[:16],
        )

    def motion(self) -> Result:
        chain = self._chain
        boundary = localize(chain, self.rules) or interruption(self.report, chain, self.rules)
        facts = [_fact("boundary", boundary)]
        refs: list[str] = []
        for stage in chain:
            name = stage.role.value
            facts.extend(
                (
                    _fact(name, stage.state),
                    _fact(name + "_onset_ns", stage.onset_ns),
                    _fact(name + "_duration_ns", stage.sustained_ns),
                    _fact(name + "_gap_ns", stage.max_gap_ns),
                )
            )
            refs.extend(self._motion_refs(stage))
        incomplete = any(m.state not in ("moving", "stopped") for m in chain)
        return Result(
            status="no_data" if not refs else "partial" if incomplete else "ok",
            facts=tuple(facts),
            evidence_ids=tuple(refs),
            quality_flags=("incomplete_chain",) if incomplete else (),
        )

    def _motion_refs(self, stage: Motion) -> tuple[str, ...]:
        ids = stage.evidence_ids
        if stage.onset_ns:
            first = next(
                e.evidence_id
                for e in self.report.evidence
                if e.role == stage.role and e.sample.log_ns == stage.onset_ns
            )
            index = ids.index(first)
            return tuple(dict.fromkeys((*ids[max(0, index - 1) : index + 1], ids[-1])))
        return _edges(ids)

    def _anchor(self) -> int | None:
        chain = self._chain
        onset = chain[-2].onset_ns or chain[-1].onset_ns
        return int(onset) if onset else None

    def navigation(self) -> Result:
        nav = inspect_navigation(self.report, self._anchor(), self.rules)
        return Result(
            status="no_data"
            if not nav.evidence_ids
            else "partial"
            if nav.state in ("unknown", "ambiguous", "blocked")
            else "ok",
            facts=(_fact("goal", nav.state),),
            evidence_ids=_edges(nav.evidence_ids),
        )

    def observation(self) -> Result:
        obs = self._observed
        monitor = obs.monitor
        config = self.report.deployment
        review = review_parameters(self.report, monitor)
        signal = "none"
        if monitor and monitor.action_type == 1:
            if monitor.polygon_name == "invalid source":
                signal = "invalid_source"
            elif monitor.polygon_name in stop_zones(self.report, review):
                signal = "configured_stop"
            else:
                signal = "other_stop"
        refs = tuple(dict.fromkeys((*obs.evidence_ids[:2], *obs.evidence_ids[-1:])))
        if config and config.investigation and len(obs.evidence_ids) <= 16:
            refs = obs.evidence_ids
        return Result(
            status="no_data" if not refs else "partial" if obs.issue else "ok",
            facts=(
                _fact("monitor", signal),
                _fact("scan", obs.state),
                _fact("age_ns", obs.scan_age_ns),
                _fact("timeout_ns", effective_timeout(self.report, review)),
                *(
                    (
                        _fact("configuration", review.status),
                        _fact("active_source_count", len(review.active_sources)),
                        _fact("timeout_source_count", len(review.timeout_sources)),
                    )
                    if review
                    else ()
                ),
                _fact("valid_return", "yes" if obs.nearest_m is not None else "no"),
            ),
            evidence_ids=refs,
            quality_flags=(obs.issue,) if obs.issue else (),
        )
