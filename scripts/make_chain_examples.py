"""Generate the same missing channel with two deployment interpretations, plus a mux."""

import json

from make_incidents import ROOT, build

OUT = ROOT.parent / "chains"


def write_case(name: str, recording: str, stages: list[str]) -> None:
    data = json.loads((ROOT / "protection.json").read_bytes())
    data.update(
        incident_id="chain-" + name, recording=recording + ".mcap", recording_adapter="ros2_mcap"
    )
    data["deployment"].update(
        control_chain=["upstream", *stages, "output", "odometry"],
        device=json.loads((ROOT.parent / "devices" / "amr.json").read_bytes()),
        motion=json.loads((ROOT.parent / "profiles" / "differential.json").read_bytes()),
    )
    if "smoothed" not in stages:
        del data["topics"]["smoothed"]
    if "arbiter" in stages:
        data["topics"]["arbiter"] = "/demo/cmd_vel_mux"
    (OUT / f"{name}.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    build(OUT / "direct.mcap", stale=False, smoother=False)
    build(OUT / "arbiter.mcap", stale=False, arbiter_stop=True)
    write_case("direct", "direct", [])
    write_case("missing", "direct", ["smoothed"])
    write_case("arbiter", "arbiter", ["smoothed", "arbiter"])
