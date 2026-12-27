"""Coordinate checkpoint, recovery, cancellation and offline policy replay."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from nav2_triage.application.investigate import Investigation, Investigator
from nav2_triage.application.ports import InputError
from nav2_triage.application.preflight import preflight
from nav2_triage.application.storage import History, RunStore, Saved, StoreError
from nav2_triage.application.tools import Checks, cache_scope, snapshot_scope
from nav2_triage.domain.verdict import Rules
from nav2_triage.harness.context import build_context
from nav2_triage.harness.events import Journal, Limits, Trace
from nav2_triage.harness.loop import CheckpointError
from nav2_triage.harness.policy import Authorize
from nav2_triage.harness.protocol import Action, Context, Inspect, Receipt

__all__ = ["Archive", "History", "StoreError"]


def check_policy(trace: Trace, choose: Callable[[Context], Action]) -> None:
    """Compare a pure policy with exact recorded requests. No tool or model dispatch."""
    if trace.status != "completed" or trace.metrics.rejected:
        raise InputError(
            "replay_gap", "Policy comparison requires a complete, accepted action sequence"
        )
    receipts: tuple[Receipt, ...] = ()
    specs = {s.name: s for s in trace.tools}
    for event in trace.events:
        if event.kind != "request" or event.attempt != 1:
            continue
        ctx = build_context(
            event.step,
            trace.scope,
            tuple(specs[n] for n in event.offered or ()),
            receipts,
            None,
            trace.limits,
            event.guidance,
        )
        proposed = choose(ctx)
        if isinstance(proposed, Inspect):
            if len(receipts) >= len(trace.receipts):
                raise InputError("replay_gap", "No recorded result for requested check")
            row = trace.receipts[len(receipts)]
            if (
                row.tool != proposed.tool
                or proposed.arguments != trace.scope
                or row.call_id != f"{trace.run_id}:{event.step}:0"
            ):
                raise InputError("replay_mismatch", "Policy requested a different action")
            receipts = (*receipts, row)
        elif proposed != trace.accepted or event.step != trace.metrics.steps:
            raise InputError("replay_mismatch", "Policy submission differs from history")
    if len(receipts) != len(trace.receipts):
        raise InputError("replay_gap", "Unconsumed receipts")


@dataclass(frozen=True, slots=True)
class Archive:
    investigator: Investigator
    store: RunStore
    choose: Callable[[Context], Action]

    def replay(self, run_id: str, *, policy: bool = False) -> Investigation:
        saved = self.store.load(run_id)
        if not saved.result:
            raise InputError("run_incomplete", "Open run. Resume or cancel before replay")
        if policy:
            if saved.journal.model_id != self.investigator.model.model_id:
                raise InputError("replay_mismatch", "Recorded policy version differs")
            check_policy(saved.result.trace, self.choose)
        return saved.result

    def execute(
        self,
        manifest: Path,
        *,
        resume: str | None = None,
        new_run_id: str | None = None,
        expected_input: str | None = None,
        limits: Limits | None = None,
        allow: Authorize | None = None,
    ) -> Investigation:
        service = self.investigator
        if new_run_id is not None and resume is not None:
            raise InputError("invalid_run_id", "Cannot reserve an ID while resuming")
        if (
            service.model.accounting != "offline_bytes"
            or service.model.model_id != "scripted_d01_v1"
        ):
            raise InputError(
                "unsupported_policy", "Persistent runs require the offline scripted policy"
            )
        with self.store.writer(create=resume is None):
            prior = self.store.load(resume) if resume is not None else None
            if prior and prior.result:
                return prior.result
            report = preflight(
                manifest, service.reader, run_id=resume if resume is not None else new_run_id
            )
            if expected_input is not None and report.input_sha256 != expected_input:
                raise InputError("snapshot_changed", "Preflight differs from the managed revision")
            rules = Rules()
            checkpoint = prior.progress if prior else None
            if prior and checkpoint:
                if (
                    prior.input_sha256 != report.input_sha256
                    or prior.recording_sha256 != report.recording_sha256
                    or prior.incident_id != report.incident_id
                    or prior.rules != rules
                    or checkpoint.scope != snapshot_scope(report)
                    or checkpoint.cache_scope not in (None, cache_scope(rules))
                    or checkpoint.model_id != service.model.model_id
                    or checkpoint.accounting != service.model.accounting
                    or checkpoint.tools != Checks(report, rules).registry().specs
                ):
                    raise InputError(
                        "snapshot_changed",
                        "Restore the same manifest, MCAP and runtime or start a new run",
                    )
                if limits and limits != checkpoint.limits:
                    raise InputError("limits_changed", "Resume cannot change limits")
                limits = checkpoint.limits
            seq = len(checkpoint.events) if checkpoint else 0

            def commit(
                progress: Journal | None = None, result: Investigation | None = None
            ) -> None:
                nonlocal seq
                state = Saved(
                    incident_id=report.incident_id,
                    input_sha256=report.input_sha256,
                    recording_sha256=report.recording_sha256,
                    rules=rules,
                    progress=progress,
                    result=result,
                )
                self.store.save(state, seq, report.evidence if not seq else ())
                seq = len(state.journal.events)

            try:
                result = service.run_snapshot(
                    report,
                    limits=limits,
                    allow=allow,
                    checkpoint=checkpoint,
                    persist=commit,
                    cancelled=lambda: self.store.cancelled(report.run_id),
                )
                commit(result=result)
                return result
            except (CheckpointError, StoreError) as exc:
                error = exc.__cause__ if isinstance(exc, CheckpointError) else exc
                if isinstance(error, StoreError):
                    if error.code == "terminal":
                        return self.replay(report.run_id)
                    if error is exc:
                        raise
                    raise error from None
                raise StoreError("checkpoint_failed", "Could not commit run checkpoint") from exc
