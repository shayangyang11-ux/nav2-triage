"""Isolated acceptance fixture. Control messages use pipes, never the production API."""

import json
import os
import secrets
import socket
import sys
from pathlib import Path
from threading import Thread

import uvicorn

from nav2_triage.adapters.storage.job_runs import BoundStore
from nav2_triage.bootstrap import local_runtime
from nav2_triage.interfaces.http.app import create_app


def pause_after_intent():
    original = BoundStore.save

    def save(self, state, previous_seq, evidence=()):
        original(self, state, previous_seq, evidence)
        if state.journal.events[-1].kind == "intent":
            print("checkpoint", flush=True)
            if sys.stdin.readline().strip() == "crash":
                os._exit(73)
            raise RuntimeError("Unexpected drill control message")

    BoundStore.save = save


def run():
    mode = sys.stdin.readline().strip()
    if mode not in ("crash", "serve"):
        raise SystemExit("Expected the acceptance runner")
    if mode == "crash":
        pause_after_intent()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        code = secrets.token_urlsafe(32)
        app = create_app(local_runtime(Path("workbench.sqlite").resolve()), port=port, code=code)
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                access_log=False,
                log_level="error",
                ws="none",
                proxy_headers=False,
                timeout_graceful_shutdown=3,
            )
        )

        def control():
            import time

            while not server.started:
                time.sleep(0.01)
            print(json.dumps([port, code]), flush=True)
            if mode == "serve":
                sys.stdin.readline()
                server.should_exit = True

        Thread(target=control, daemon=True).start()
        server.run(sockets=[listener])
        if not server.started:
            raise SystemExit(1)


if __name__ == "__main__":
    run()
