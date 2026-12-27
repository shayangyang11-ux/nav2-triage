"""Export the actual workbench routes without opening a database or a listening socket."""

import json
from pathlib import Path

from nav2_triage.bootstrap import local_runtime
from nav2_triage.interfaces.http.app import create_app

if __name__ == "__main__":
    web = Path(__file__).resolve().parents[1] / "web"
    app = create_app(local_runtime(web / "unused.sqlite"), port=8765, code="")
    (web / "openapi.json").write_text(
        json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf8",
        newline="\n",
    )
