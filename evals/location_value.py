"""Paired attribution on historical fixes. Only the host can rank undisclosed blocks."""

from evals import nav2_agent, visible_policy
from evals.nav2_review import KEY, measure_location
from evals.nav2_search import INCIDENTS
from nav2_triage.application.stop_inquiry import digest


def _trial(search, pair, policy, turns=()):
    windows = search.inspect(pair) if pair else []
    size = sum(len(w.show().encode()) + 48 for w in windows)
    if size > 25500:
        raise ValueError("Disclosure exceeds the shared source budget")
    if policy == "agent":
        action = turns[1].action if len(turns) == 2 else None
        choice = (action.file, action.line) if isinstance(action, nav2_agent.Location) else None
    else:
        choice = visible_policy.locate(search.symptom, windows, enhanced=policy != "plain")
    if choice and not any(w.contains(*choice) for w in windows):
        raise ValueError("Decision cites undisclosed evidence")
    known = all(nav2_agent.allowed(t.usage, i) for i, t in enumerate(turns))
    metrics = dict(
        excerpt_bytes=size,
        view_sha256=digest(search.symptom, search.view(windows)),
        cited=bool(choice),
        steps=int(bool(pair) or bool(turns))
        + int(bool(pair) and (policy != "agent" or len(turns) == 2)),
        requests=len(turns),
        request_sha256=[t.request_sha256 for t in turns],
        returned_models=[t.model for t in turns],
        statuses=[t.status for t in turns],
        input_tokens=sum(t.usage.input_tokens for t in turns) if known else None,
        output_tokens=sum(t.usage.output_tokens for t in turns) if known else None,
        tokens=sum(t.usage.input_tokens + t.usage.output_tokens for t in turns) if known else None,
        cost_microcny=sum(t.usage.cost_microcny for t in turns) if known else None,
    )
    return pair, windows, choice, metrics


def case(search, revision, replay, *, labels=KEY):
    trials = {}
    proposal = None
    for name in ("plain", "enhanced"):
        pair = visible_policy.select_files(
            search.symptom, search.catalog, enhanced=name == "enhanced"
        )
        trials[name] = _trial(search, pair, name)
    if replay is not None:
        selected = replay[0].action if replay else None
        pair = (selected.first, selected.second) if isinstance(selected, nav2_agent.Pair) else ()
        # The hybrid uses only the first recorded call, never the model's line selection.
        trials["hybrid"] = _trial(search, pair, "hybrid", replay[:1])
        trials["agent"] = _trial(search, pair, "agent", replay)
        if len(replay) == 2 and isinstance(replay[1].action, nav2_agent.Location):
            action = replay[1].action
            proposal = dict(mechanism=action.mechanism, probe=action.probe)
    # No label, post-fix source or full-index location rank is passed into a policy.
    fix, target, anchors, title = labels[revision]
    results = {}
    for name, (pair, windows, choice, metrics) in trials.items():
        row = measure_location(search, target, anchors, pair, windows, choice)
        results[name] = dict(**row, **metrics)
    full_pair = search.choose()
    full_view = search.inspect(full_pair)
    reference = measure_location(
        search, target, anchors, full_pair, full_view, search.locate(full_pair, full_view)
    )
    return dict(
        revision=revision,
        title=title,
        fix=fix,
        target=target,
        anchors=list(anchors),
        symptom=search.symptom,
        source_sha256=search.pin,
        methods=results,
        proposal=proposal,
        full_index=reference,
    )


def paired(cases, reference, other):
    result = {}
    for metric in ("retrieved", "visible", "correct_file", "nearby", "exact"):
        gain, loss = [], []
        for i, c in enumerate(cases, 1):
            a, b = (c["methods"][k][metric] for k in (reference, other))
            if a != b:
                (gain if b else loss).append(i)
        result[metric] = dict(gains=gain, losses=loss, ties=len(cases) - len(gain) - len(loss))
    return dict(reference=reference, other=other, metrics=result)


def evaluate(cache, record=None):
    # campaign with no approval is the pinned, offline receipt verifier.
    turns = nav2_agent.campaign(cache, record) if record is not None else None
    return compare(nav2_agent.load(cache), INCIDENTS, KEY, turns)


def compare(items, revisions, labels, turns):
    cases = []
    for i, (rev, search) in enumerate(zip(revisions, items, strict=True)):
        replay = [t for j, t in turns if i == j] if turns is not None else None
        cases.append(case(search, rev, replay, labels=labels))
    summary = {}
    for method in cases[0]["methods"]:
        rows = [c["methods"][method] for c in cases]
        summary[method] = {
            key: sum(r[key] for r in rows) if all(r[key] is not None for r in rows) else None
            for key in (
                "retrieved",
                "visible",
                "correct_file",
                "nearby",
                "exact",
                "cited",
                "steps",
                "requests",
                "tokens",
                "cost_microcny",
                "excerpt_bytes",
            )
        }
        summary[method]["wrong_file"] = sum(r["cited"] and not r["correct_file"] for r in rows)
        summary[method]["abstained"] = len(rows) - summary[method]["cited"]
    comparisons = [paired(cases, "plain", "enhanced")]
    if turns is not None:
        comparisons.extend(
            paired(cases, left, right)
            for left, right in (("enhanced", "agent"), ("enhanced", "hybrid"), ("hybrid", "agent"))
        )
    return dict(
        cases=cases,
        summary=summary,
        comparisons=comparisons,
        full_index_reference={
            name: sum(c["full_index"][name] for c in cases)
            for name in ("correct_file", "nearby", "exact")
        },
        max_files=2,
        max_lines_submitted=1,
        max_excerpt_bytes=25500,
        model=nav2_agent.PROFILE.model if turns is not None else None,
        historical_requests=len(turns or []),
        runtime_verified=False,
    )
