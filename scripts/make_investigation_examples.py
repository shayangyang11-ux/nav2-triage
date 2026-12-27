"""Give public evaluation scenarios an explicit investigation policy without relabeling them."""

import json
import shutil
import tempfile
from pathlib import Path

from evals.corpus import generate

ROOT = Path(__file__).resolve().parents[1] / "examples"


def build(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        cases = generate(Path(tmp) / "corpus")
        for name, key in (("stale", "A03"), ("first-frame", "A04"), ("tf", "A05")):
            manifest = cases[key]
            data = json.loads(manifest.read_bytes())
            filename = f"{name}.mcap"
            shutil.copyfile(manifest.with_name(data["recording"]), target / filename)
            data.update(incident_id=f"followup-{key}", recording=filename)
            data["topics"]["rosout"] = "/rosout"
            data["deployment"].update(
                device=json.loads((ROOT / "devices/amr.json").read_bytes()),
                motion=json.loads((ROOT / "profiles/differential.json").read_bytes()),
                investigation={
                    "schema_version": "invalid_source/v1",
                    "logger": "collision_monitor",
                    "source_frame": "laser",
                    "target_frame": "base_link",
                },
            )
            (target / f"{name}.json").write_text(
                json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n"
            )


if __name__ == "__main__":
    build(ROOT / "investigation")
