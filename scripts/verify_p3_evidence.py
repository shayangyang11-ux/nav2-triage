"""Recount the pinned M4 reporter observations offline, without running reporter code."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

REFERENCES = Path(__file__).resolve().parents[1] / "evals/p3/references.json"


def recount(results: list[dict], expected: int) -> dict:
    if sorted(row["repeat"] for row in results) != list(range(expected)):
        raise ValueError("Incomplete or duplicated observations")
    observations = []
    for row in results:
        arms = row["velocity"]["arms"]
        off = arms["configured_false"]
        on = arms["configured_true"]
        live = arms["dynamic_false_to_true"]
        if not (
            row["status"] == "observed"
            and off["initial_scale"] is off["parameter_readback"] is False
            and on["initial_scale"] is on["parameter_readback"] is True
            and live["initial_scale"] is False
            and live["dynamic_scale"] is True
            and live["parameter_update_success"] is True
            and live["parameter_readback"] is True
            and off["first_output"] != on["first_output"]
        ):
            raise ValueError(f"Unusable controls or update for repeat {row['repeat']}")
        observations.append(
            {
                "repeat": row["repeat"],
                "off": off["first_output"],
                "on": on["first_output"],
                "updated": live["first_output"],
            }
        )
    return {
        "source": "reporter_archive_only",
        "matches_off": sum(obs["updated"] == obs["off"] for obs in observations),
        "matches_on": sum(obs["updated"] == obs["on"] for obs in observations),
        "observations": observations,
    }


def verify(path: Path) -> dict:
    archive = json.loads(REFERENCES.read_text("utf-8"))["cases"]["m4"]["archive"]
    with path.open("rb") as stream:
        data = stream.read(archive["bytes"] + 1)
    if len(data) != archive["bytes"] or sha256(data).hexdigest() != archive["sha256"]:
        raise ValueError("Expected the pinned M4 summary.json, byte for byte")
    return recount(json.loads(data)["results"], archive["repetitions"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.summary), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
