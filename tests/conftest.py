import json
import shutil
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "stop"


@pytest.fixture
def case(tmp_path: Path) -> Path:
    shutil.copy(EXAMPLE / "stop.mcap", tmp_path)
    return Path(shutil.copy(EXAMPLE / "manifest.json", tmp_path))


@pytest.fixture
def update(case: Path):
    def replace(**overrides: object) -> Path:
        manifest = json.loads(case.read_text(encoding="utf-8"))
        case.write_text(json.dumps(manifest | overrides), encoding="utf-8")
        return case

    return replace
