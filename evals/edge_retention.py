"""Score only after selection and serialization. One budget per source recording."""

from dataclasses import asdict, dataclass

from edge.episodes import EpisodeBudget
from evals.edge_clips import export_clips
from evals.edge_timing import replay, score

POLL_MS = 100


@dataclass(frozen=True)
class Limits:
    max_windows: int = 2
    max_duration_ms: int = 4000
    max_mcap_bytes: int = 1048576

    def __post_init__(self):
        if type(self.max_mcap_bytes) is not int or not 1 <= self.max_mcap_bytes <= 32 * 1024**2:
            raise ValueError("Expected MCAP budget in [1, 33554432] bytes")
        self.policy(0, 1, 1, 1)

    def policy(self, start, end, pre, post):
        return EpisodeBudget(
            start,
            end,
            pre_ms=pre,
            post_ms=post,
            max_windows=self.max_windows,
            max_duration_ms=self.max_duration_ms,
        )


def coverage(label, clips):
    if label.response_ms is None:
        return {"covered_by": None, "reason": "unknown_response"}
    for clip in clips:
        if clip["start_ms"] <= label.start_ms and label.response_ms < clip["end_ms"]:
            result = clip["status"]
            if result == "saved":
                if clip["first_scan_ms"] is None or clip["first_scan_ms"] >= label.start_ms:
                    result = "missing_prior_scan"
                elif label.response_ms not in clip["responses_ms"]:
                    result = "missing_response"
                else:
                    return {"covered_by": clip["index"], "reason": "retained"}
            return {"covered_by": None, "reason": result}
    return {"covered_by": None, "reason": "outside_windows"}


def trial(recording, config, limits, folder, verify, *, peer=(), observe=None):
    identity, frames, _, _ = recording
    start, end = identity["start_ms"], identity["end_ms"]
    alerts = replay(
        frames,
        start,
        end,
        repeat_ms=config.repeat_ms,
        silence_ms=config.silence_ms,
        poll_ms=POLL_MS,
        peer=peer,
        observe=observe,
    )
    return retain(recording, alerts, config, limits, folder, verify)


def retain(recording, alerts, config, limits, folder, verify):
    identity, _, labels, source = recording
    start, end = identity["start_ms"], identity["end_ms"]
    policy = limits.policy(start, end, config.pre_ms, config.post_ms)
    decisions = [{**asdict(a), **asdict(policy.offer(a.at_ms))} for a in alerts]
    clips = export_clips(source, identity, policy.windows, limits.max_mcap_bytes, folder, verify)
    baseline = score(labels, alerts, start, end, pre_ms=config.pre_ms, post_ms=config.post_ms)
    return {
        **identity,
        "source_bytes": source.stat().st_size,
        "decisions": decisions,
        "reserved_ms": policy.used_ms,
        "clips": clips,
        "events": [{**asdict(m), **coverage(m.label, clips)} for m in baseline.events],
        "false_alarms": [asdict(a) for a in baseline.false_alarms],
    }


def summarize(rows):
    events = [e for r in rows for e in r["events"]]
    clips = [c for r in rows for c in r["clips"]]
    saved = [c for c in clips if c["status"] == "saved"]
    return {
        "recordings": len(rows),
        "events": len(events),
        "hits": sum(e["alert"] is not None for e in events),
        "false_alarms": sum(len(r["false_alarms"]) for r in rows),
        "known_responses": sum(e["label"]["response_ms"] is not None for e in events),
        "first_window_coverage": sum(e["in_first_window"] is True for e in events),
        "retained": sum(e["covered_by"] is not None for e in events),
        "refused_alarms": sum(d["index"] is None for r in rows for d in r["decisions"]),
        "byte_limit": sum(c["status"] == "byte_limit" for c in clips),
        "empty": sum(c["status"] == "empty" for c in clips),
        "clips": len(saved),
        "partial": sum(c["preflight"] == "partial" for c in saved),
        "mcap_bytes": sum(c["bytes"] for c in saved),
        "source_bytes": sum(r["source_bytes"] for r in rows),
    }
