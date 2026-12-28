"""Falsify a single proposed mechanism against evidence the proposer did not see."""

import ast
from hashlib import sha256
from typing import Literal

from evals.discovery_cases import parse_source
from evals.discovery_rules import Proposal, static_proposal
from nav2_triage.application.stop_inquiry import digest
from nav2_triage.diagnostics.stamp_expression import Expression, inputs
from nav2_triage.diagnostics.stamp_hypotheses import NAMES
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest


class Submission(Contract):
    schema_version: Literal["stamp-proposal/v1"]
    request_sha256: Digest
    proposal: Proposal


def packet(case):
    visible = case.visible()
    # Preserve nanoseconds when exporting to clients using IEEE-754 numbers.
    visible["observations"] = [
        {k: str(v) for k, v in row.items()} for row in visible["observations"]
    ]
    return dict(
        schema_version="stamp-request/v1",
        request_sha256=digest("stamp-request/v1", case.binding, case.paths, visible),
        **visible,
    )


def differences(case):
    # Eliminate a closed hypothesis only with a concrete contrary observation.
    first = {}
    for i, p in enumerate(case.probes):
        for name, v in zip(NAMES, p.predict(), strict=True):
            if v != int(p.published_ns) and name not in first:
                first[name] = dict(index=i, predicted_ns=str(v), observed_ns=p.published_ns)
    return dict(
        first_counterexamples=first,
        remaining_visible=[n for n in NAMES if n not in first or first[n]["index"] >= case.split],
        remaining_all=[n for n in NAMES if n not in first],
    )


def source_site(case, proposal):
    text = case.files.get(proposal.file)
    if not text:
        return None
    tree = parse_source(text)
    sites = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Return) and n.value is not None and n.lineno == proposal.line
    ]
    if len(sites) != 1:
        return None
    line = text.splitlines()[proposal.line - 1]
    return dict(
        file=case.paths[proposal.file],
        line=proposal.line,
        line_sha256=sha256(line.encode()).hexdigest(),
    )


def review(case, proposal, known):
    if proposal is None:
        return dict(status="no_proposal")
    info = dict(proposal=proposal.model_dump())
    try:
        expr = Expression.parse(proposal.expression)
        site = source_site(case, proposal)
    except ValueError:
        return dict(**info, status="invalid")
    if site is None:
        return dict(**info, status="unbound_line")
    results = []
    for i, p in enumerate(case.probes):
        try:
            prediction = str(expr.predict(p.frames))
        except ValueError:
            prediction = None
        results.append(
            dict(
                index=i,
                reserved=i >= case.split,
                expected_ns=prediction,
                observed_ns=p.published_ns,
                match=prediction == p.published_ns,
            )
        )
    visible_ok = all(r["match"] for r in results[: case.split])
    misses = [r["index"] for r in results if not r["match"]]
    feature_vectors = [tuple(inputs(p.frames).values()) for p in case.probes]
    new = len(set(feature_vectors[case.split :]) - set(feature_vectors[: case.split]))
    if not visible_ok:
        status = "visible_mismatch"
    elif misses:
        status = "refuted"
    elif new < 2:
        status = "insufficient"
    elif known["remaining_all"]:
        status = "known_compatible"
    else:
        status = "novel_candidate"
    location_match = (
        (proposal.file, proposal.line) == case.target if case.target is not None else None
    )
    return dict(
        **info,
        status=status,
        site=site,
        location_match=location_match,
        distinct_reserved=new,
        checks=results,
        mismatches=misses,
    )


def impact(probe, timeout):
    """Integer tick interval with different freshness outcomes if this frame remains latest."""
    arrival, stamp = map(int, probe.frames[-1])
    published = int(probe.published_ns)
    start = max(arrival, min(stamp, published) + timeout + 1)
    end = max(stamp, published) + timeout
    if start > end:
        return None
    return dict(
        start_ns=str(start), end_ns=str(end), direction="earlier" if published < stamp else "later"
    )


def evaluate(cases, *, turns=None, submission=None, timeout=None):
    if timeout is not None and not 0 < timeout <= 60000000000:
        raise ValueError("Expected a positive timeout of at most 60 seconds")
    if submission is not None and (
        turns is not None
        or len(cases) != 1
        or submission.request_sha256 != packet(cases[0])["request_sha256"]
    ):
        raise ValueError("Proposal is not bound to this visible request")
    rows = []
    for i, case in enumerate(cases):
        known = differences(case)
        static = static_proposal(case.files, case.paths)
        methods = {"static": review(case, static, known)}
        if turns is not None:
            t = turns[i] if i < len(turns) else None
            methods["flash"] = review(case, t.proposal if t else None, known)
            methods["flash"]["response"] = t.status if t else "not_run"
        if submission:
            methods["imported"] = review(case, submission.proposal, known)
        probes = [
            dict(
                index=j,
                reserved=j >= case.split,
                reference=p.evidence_sha256,
                values={k: str(v) for k, v in inputs(p.frames).items()},
                published_ns=p.published_ns,
                impact=impact(p, timeout) if timeout else None,
            )
            for j, p in enumerate(case.probes)
        ]
        rows.append(
            dict(
                label=case.label,
                id=case.identity(),
                binding=case.binding,
                request_sha256=packet(case)["request_sha256"],
                known=known,
                sources={
                    k: dict(path=case.paths[k], text_sha256=sha256(v.encode()).hexdigest())
                    for k, v in case.files.items()
                },
                methods=methods,
                observations=probes,
            )
        )
    summary = {}
    for k in rows[0]["methods"]:
        results = [r["methods"][k] for r in rows]
        summary[k] = dict(
            novel=sum(r["status"] == "novel_candidate" for r in results),
            located=sum(
                r["status"] == "novel_candidate" and r.get("location_match") is True
                for r in results
            ),
            compatible=sum(r["status"] == "known_compatible" for r in results),
            refuted=sum(r["status"] == "refuted" for r in results),
        )
    metering = None
    if turns is not None:
        metering = dict(
            requests=len(turns),
            known=all(t.usage is not None for t in turns),
            estimated_microcny=sum(t.usage.cost_microcny for t in turns if t.usage),
            models=[t.model for t in turns],
        )
    return dict(
        schema_version="discovery-review/v1",
        cases=rows,
        summary=summary,
        timeout_ns=str(timeout) if timeout else None,
        metering=metering,
        deployment_authorized=False,
    )
