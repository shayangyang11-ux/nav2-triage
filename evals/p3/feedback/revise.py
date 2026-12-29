"""Two fixed revision opportunities per seed and condition. No grading in this module."""

import json
import os
import re

from evals.edge_clips import artifact
from evals.p3.design import action, design
from evals.p3.flash import INSTRUCTION, PROFILE, ROLES, Flash, payload
from evals.p3.program import CHANNELS, MAX_OPS, OPS, READS, RESERVE, TICKET
from nav2_triage.adapters.models.cloud import CloudModel, post
from nav2_triage.adapters.models.disclosure import unique
from nav2_triage.application.stop_inquiry import digest
from scripts.compare_edge import directory, encode

from .evidence import TRACE_SHA, identifiers, observe, old_counts, seeds

ROUNDS = 2
# Counterbalance which condition goes first. Each request uses a fresh context.
ORDER = (("general", False), ("general", True), ("investigator", True), ("investigator", False))
TASK = """Review your prior test for this incident. Submit a full replacement test, or keep it if sound.
Mark in suspect only prior assertion IDs you judge incorrect as test requirements, not simply all checks failing on a buggy implementation. Use [] if none. An ID starts with the 1-based run number, then window (initial after setup, delta after edit, resize after resize), then instruction.
If present, measurements are message counts per channel in each run and window, identical over five replays on the reported system. Its behavior may be defective. Counts are not requirements. No other tools or explanations. Call decide once.
""" + INSTRUCTION[INSTRUCTION.index("Tests should pass") :]


def body(role, runs, measurements):
    # Reuse the original operation vocabulary and transport, never accept arbitrary source text.
    ids = list(identifiers(runs))
    request = json.loads(payload(role, {}))
    params = request["tools"][0]["function"]["parameters"]
    params["required"] = ["suspect", "runs"]
    props = params["properties"]
    del props["action"]
    props["suspect"] = dict(type="array", items=dict(type="string", enum=ids), maxItems=len(ids))
    data = dict(
        ticket=TICKET, source={"endpoints": READS["endpoints"]}, prior=runs, channels=list(CHANNELS)
    )
    if measurements is not None:
        data["measurements"] = measurements
    request["messages"][0]["content"] = ROLES[role] + " " + TASK
    request["messages"][1]["content"] = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    raw = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode()
    if len(raw) + 1024 > 8192:
        raise ValueError("Revision exceeds approved reservation")
    return raw


def disclosure():
    original = seeds()
    counts = old_counts()
    manifest = dict(
        protocol="k7-revision/1",
        model=PROFILE.model,
        endpoint=PROFILE.endpoint,
        order=ORDER,
        rounds=ROUNDS,
        max_requests=ROUNDS * len(ORDER),
        reserved_microcny=ROUNDS * len(ORDER) * RESERVE,
        first_requests=[
            digest(
                body(
                    role, original[role], observe(original[role], counts) if feedback else None
                ).decode()
            )
            for role, feedback in ORDER
        ],
        channels=CHANNELS,
        counts=counts,
        trace=TRACE_SHA,
        ops=OPS,
        max_ops=MAX_OPS,
    )
    return dict(**manifest, approval=digest(manifest))


class Revision(Flash):
    def __init__(self, name, folder, client, raw, runs):
        self.raw = raw
        self.ids = identifiers(runs)
        self.suspect = None
        super().__init__(name, folder, {digest(raw.decode())}, client)

    def request(self, context):
        if (
            context.step != 1
            or context.receipts
            or context.scope.recording_id != digest(self.raw.decode())
        ):
            raise ValueError("Unexpected revision context")
        return self.raw

    def interpret(self, context, text):
        candidate = json.loads(text, object_pairs_hook=unique)
        if not isinstance(candidate, dict) or set(candidate) != {"suspect", "runs"}:
            raise ValueError("Invalid revision")
        ids = candidate["suspect"]
        if (
            not isinstance(ids, list)
            or any(type(i) is not str or i not in self.ids for i in ids)
            or len(ids) != len(set(ids))
        ):
            raise ValueError("Unknown assertion reference")
        wire = action(self, context, dict(action="submit", runs=candidate["runs"]))
        self.suspect = ids
        return candidate, wire


def campaign(folder, approval=None, transport=post):
    manifest = disclosure()
    replay = approval is None
    client = None
    if not replay:
        if approval != manifest["approval"]:
            raise ValueError("Disclosure mismatch")
        key = os.environ.get(PROFILE.key_variable, "")
        if not re.fullmatch("[!-~]{8,512}", key):
            raise ValueError("Missing key")
        client = CloudModel(PROFILE, key, transport)
    directory(folder, replay)
    artifact(folder / "manifest.json", encode(manifest), replay)
    original = seeds()
    histories = {}
    stop = False
    for role, feedback in ORDER:
        label = role + ("_feedback" if feedback else "_retry")
        runs = original[role]
        history = []
        histories[label] = history
        for number in range(1, ROUNDS + 1):
            observed = observe(runs, manifest["counts"]) if feedback else None
            raw = body(role, runs, observed)
            request = digest(raw.decode())
            model = Revision(f"{label}_{number}", folder, client, raw, runs)
            row = design(model, revision_id=request)
            if row["calls"] != 1 or model.calls != 1 or row["reason"] == "model_error":
                raise ValueError("Invalid or missing revision receipt")
            history.append(
                dict(
                    request=request,
                    measurements=observed,
                    prior=digest(runs),
                    suspect=model.suspect,
                    **row,
                )
            )
            if not row["usage"]:
                stop = True
                break
            if row["status"] != "completed":
                break
            runs = row["runs"]
        if stop:
            break
    artifact(folder / "revisions.json", encode(histories), replay)
    return histories
