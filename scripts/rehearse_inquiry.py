"""EA-019. Rehearse both source paths and all linked gates without approving anything."""

import argparse
import json
from dataclasses import replace
from pathlib import Path

from nav2_triage.application.ports import InputError
from nav2_triage.application.workbench.source_review import BoundSample, InquirySettings
from nav2_triage.bootstrap import local_engineering, local_runtime
from scripts.engineering_catalog import demo


def rehearse(folder: Path, *, verify: bool = False) -> dict:
    if not verify:
        folder.mkdir(parents=True, exist_ok=False)
        demo(folder)
    path = folder / "desk.sqlite"
    if not path.is_file():
        raise ValueError("Missing rehearsal database")
    service = local_engineering(path, folder / "project.json")
    settings = service.project.inquiry
    if not service.project.demo or not settings or not settings.demo_comparison:
        raise ValueError("Only the isolated EA-019 demo is supported")
    rt = local_runtime(path)
    with rt.queue.owner(False):
        cases = rt.bench.repository.recent(2).cases
        if len(cases) != 1:
            raise ValueError("Expected one demonstration case")
        cid = cases[0].case_id
        detail = rt.queue.detail(cid)
        run = detail.selected_run_id
        args = (rt, cid, run)
        before = service.panel(*args)
        if not before.inquiry or not before.inquiry.comparison:
            raise ValueError("Missing comparison")
        a, b = before.inquiry.primary, before.inquiry.comparison
        if (
            not a.site
            or not a.event
            or a.next_check != "pair_input_output"
            or b.event != a.event
            or b.next_check != "confirm_deployment"
            or b.tools
            or b.site
            or b.path
        ):
            raise ValueError("Expected localized and held paths for the same event")
        # Rebind the same comparison as an active sample. A direct prepare must be held.
        active = InquirySettings(
            readback=BoundSample(input_sha256=a.input_sha256, sample=settings.demo_comparison)
        )
        held = replace(
            service,
            project=service.project.model_copy(update={"inquiry": active}),
            output=folder / "held",
        )
        blocked = held.panel(*args, detail.case.version)
        if (
            blocked.patch
            or blocked.versions
            or held.output.exists()
            or not blocked.inquiry
            or blocked.inquiry.primary != b
        ):
            raise ValueError("Conflicting readback failed to stop preparation")
        panel = before if verify else service.panel(*args, detail.case.version)
        if (
            not panel.patch
            or panel.superseded
            or panel.catalog != "linked"
            or panel.patch.commit != a.commit
            or panel.patch.line != a.site.stamp_line
            or panel.patch.scan_id != a.event.frames[-1].evidence_id
            or panel.patch.monitor_id != a.event.monitor_id
            or panel.inquiry != before.inquiry
        ):
            raise ValueError("Case, publisher, patch and regression links disagree")
        failures = {
            v.gate.request.candidate.name: sum(
                row.observed.status != "passed" for row in v.gate.checks
            )
            for v in panel.versions
        }
        if failures != {"relay_v2": 0, "freeze_v2": 6, "retime_v2": 2}:
            raise ValueError("Unexpected regression outcome")
        if rt.queue.detail(cid) != detail:
            raise ValueError("Case changed during rehearsal")
        report = dict(
            protocol="case-rehearsal/v1",
            case_id=cid,
            run_id=run,
            scope="synthetic_offline",
            inquiry=before.inquiry.model_dump(mode="json"),
            conflict_blocked=True,
            review_id=panel.patch.review_id,
            candidate_sha256=panel.patch.candidate_sha256,
            catalog_sha256=service.project.catalog_sha256,
            failed_checks=failures,
        )
        data = (json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()
        target = folder / "rehearsal.json"
        if verify:
            if (
                target.is_symlink()
                or target.stat().st_size != len(data)
                or target.read_bytes() != data
            ):
                raise ValueError("Rehearsal record mismatch")
        else:
            with target.open("xb") as stream:
                stream.write(data)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        result = rehearse(args.output, verify=args.verify)
    except (InputError, OSError, ValueError) as exc:
        parser.error(str(exc))
    print(
        "case",
        result["case_id"],
        "conflict blocked",
        result["conflict_blocked"],
        "failed checks",
        result["failed_checks"],
    )


if __name__ == "__main__":
    main()
