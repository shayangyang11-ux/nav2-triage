"""Build a deterministic, data-free site deployment from an explicit allowlist."""

import argparse
import hashlib
import io
import json
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from edge.linear import Model

ROOT = Path(__file__).resolve().parents[1]
MODULES = (
    "__init__",
    "collector_guard",
    "health",
    "linear",
    "live",
    "quality",
    "record",
    "recording",
    "ros2_probe",
    "ros2_recorder",
    "runtime",
    "runtime_probe",
    "sensing",
    "service",
    "deployment",
    "timing",
    "window",
    "worker",
)


def package():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"][
        "version"
    ]
    weights = ROOT / "examples/edge/logit-v1.json"
    model = Model.load(weights, hashlib.sha256(weights.read_bytes()).hexdigest())
    files = {f"edge/{name}.py": (ROOT / f"edge/{name}.py").read_bytes() for name in MODULES}
    files.update(
        {
            "__main__.py": b"from edge.service import main\n\nif __name__ == '__main__':\n    main()\n",
            "model.json": weights.read_bytes(),
            "LICENSE": (ROOT / "LICENSE").read_bytes(),
            "release.json": json.dumps(
                {"version": version, "model_sha256": model.digest, "model_version": model.version},
                sort_keys=True,
            ).encode(),
        }
    )
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, data in sorted(files.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
    return stream.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    path = parser.parse_args().output
    binary = package()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(binary)
    print(hashlib.sha256(binary).hexdigest(), path)


if __name__ == "__main__":
    main()
