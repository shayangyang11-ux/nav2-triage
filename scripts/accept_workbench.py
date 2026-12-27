"""Offline NT-012 acceptance. Only synthetic fixtures in new temporary workspaces."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from http.client import HTTPConnection
from importlib.metadata import version
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic

from nav2_triage.adapters.storage.service_schema import DDL
from nav2_triage.adapters.storage.sqlite import SQLiteStore
from nav2_triage.application.history import Archive
from nav2_triage.bootstrap import local_runtime

SCRIPTS = Path(__file__).resolve().parent
FIRST = SCRIPTS.parent / "examples/investigation/tf.json"
PYTHON = [sys.executable, "-I", "-B", "-X", "utf8"]
ENV = {
    k: v
    for k, v in os.environ.items()
    if k.upper()
    in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "SYSTEMDRIVE"}
}


def check(ok, description):
    if not ok:
        raise RuntimeError(description)


class Client:
    def __init__(self, port, code):
        self.port = port
        self.headers = {"Origin": f"http://127.0.0.1:{port}"}
        with self.connection(
            "session", method="POST", headers={"Authorization": "Bearer " + code}
        ) as r:
            check(r.status == 200, "Session refused")
            self.headers["Cookie"] = r.getheader("Set-Cookie").split(";")[0]
            self.headers["X-CSRF-Token"] = json.loads(r.read())["csrf_token"]

    @contextmanager
    def connection(self, path, *, method="GET", data=None, headers=None):
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=15)) as conn:
            conn.request(
                method,
                "/api/v1/" + path,
                body=json.dumps(data) if data else None,
                headers=self.headers | (headers or {}),
            )
            with conn.getresponse() as response:
                yield response

    def request(self, path, *, key=None, etag=None, data=None, status=200):
        headers = {}
        if key:
            headers = {
                "Idempotency-Key": key,
                "If-Match": f'"{etag}"',
                "Content-Type": "application/json",
            }
        with self.connection(
            path, method="POST" if key else "GET", data=data, headers=headers
        ) as r:
            result = json.loads(r.read())
            check(r.status == status, f"{path} HTTP {r.status} {result.get('code', '')}")
            return result

    def stream(self, rid, after=0, cut=None):
        events = []
        with self.connection(
            f"runs/{rid}/events?after=0", headers={"Last-Event-ID": str(after)}
        ) as r:
            check(
                r.status == 200 and r.getheader("content-type").startswith("text/event-stream"),
                "SSE unavailable",
            )
            cursor = None
            for line in r:
                if line.startswith(b"id: "):
                    cursor = int(line[4:])
                elif line.startswith(b"data: "):
                    event = json.loads(line[6:])["event"]
                    check(
                        cursor == event["seq"] == after + len(events) + 1,
                        "Non-contiguous event stream",
                    )
                    events.append(event)
                    if len(events) == cut:
                        break
        return events


@contextmanager
def service(folder, mode="serve"):
    with subprocess.Popen(
        [*PYTHON, SCRIPTS / "trial_server.py"],
        cwd=folder,
        env=ENV,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as proc:
        messages = Queue()

        def reader():
            for line in proc.stdout:
                messages.put(line.strip())
            messages.put(None)

        Thread(target=reader, daemon=True).start()

        def send(command):
            print(command, file=proc.stdin, flush=True)

        def read():
            line = messages.get(timeout=25)
            check(line is not None, "Trial service stopped unexpectedly")
            return line

        try:
            send(mode)
            client = Client(*json.loads(read()))
            yield client, read
            send("stop" if mode == "serve" else "crash")
            check(
                proc.wait(timeout=15) == (0 if mode == "serve" else 73), "Unexpected service exit"
            )
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            proc.stdin.close()


def migration(root, old):
    db = root / f"old-{old}.sqlite"
    runtime = local_runtime(db)
    ticket = runtime.bench.create(FIRST, "Legacy incident")
    policy = runtime.archive(None)
    archived = Archive(policy.investigator, SQLiteStore(db), policy.choose).execute(FIRST)
    rid = archived.trace.run_id
    ticket = runtime.bench.link(ticket.case_id, ticket.version, 1, rid)
    if old == 3:
        with closing(sqlite3.connect(db)) as conn, conn:
            for sql in DDL:
                conn.execute(sql)
            conn.execute("PRAGMA user_version=3")
    with runtime.queue.owner(True):
        check(runtime.queue.detail(ticket.case_id).selected_run_id == rid, "Lost prior run")
        check(runtime.archive(None).replay(rid, policy=True) == archived, "Upgraded replay changed")
        with closing(sqlite3.connect(db)) as conn:
            check(conn.execute("PRAGMA user_version").fetchone() == (4,), "Upgrade missing")
    restored = root / f"restored-{old}.sqlite"
    shutil.copyfile(f"{db}.v{old}.bak", restored)
    shutil.copytree(str(db) + ".assets", str(restored) + ".assets")
    with closing(sqlite3.connect(restored)) as conn:
        check(conn.execute("PRAGMA user_version").fetchone() == (old,), "Wrong rollback version")
        check(conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Invalid backup")
        check(not conn.execute("PRAGMA foreign_key_check").fetchall(), "Broken references")
    copy = local_runtime(restored)
    check(copy.bench.verify(ticket.case_id) == ticket, "Rollback changed case")
    check(
        copy.bench.report(ticket.case_id, rid, copy.archive(None)).investigation == archived,
        "Rollback replay changed",
    )
    return {"from": old, "upgraded_to": 4, "restored_to": old, "verified_run": rid}


def recovery(root, *, exhaust=False):
    folder = root / ("budget" if exhaust else "restart")
    fixture = FIRST if exhaust else SCRIPTS.parent / "examples/incidents/stale.json"
    folder.mkdir()
    runtime = local_runtime(folder / "workbench.sqlite")
    with runtime.queue.owner(False):
        ticket = runtime.bench.create(fixture, "Restart drill")
    cid = ticket.case_id
    with service(folder, "crash") as (api, read):
        job = api.request(
            f"revisions/{ticket.revisions[0].revision_id}/runs",
            key="start",
            etag=1,
            data={"limits": {"tokens": 59000}},
            status=202,
        )
        check(read() == "checkpoint", "Expected a committed intent")
        old = api.request("jobs/" + job["job_id"])
        rid = old["run_id"]
        base = "runs/" + rid
        before = api.request(base)
        prefix = api.stream(rid, cut=2)
        check(
            len(prefix) == 2 and before["events"][-1]["kind"] == "intent",
            "Unexpected disconnect point",
        )
        check(before["status"] == "open" and before["decision"] is None, "Premature publication")
    with service(folder) as (api, _):
        detail = api.request("cases/" + cid)
        check(
            detail["latest_job"]["status"] == "interrupted" and not detail["selected_run_id"],
            "Lost interruption",
        )
        args = {"key": "resume", "etag": detail["case"]["version"], "status": 202}
        resumed = api.request(base + "/resume", **args)
        check(
            api.request(base + "/resume", **args)["job_id"] == resumed["job_id"], "Duplicate resume"
        )
        remaining = api.stream(rid, after=len(prefix))
        final = api.request(base)
        if exhaust:
            check(
                final["status"] == "failed"
                and final["decision"] is None
                and final["events"][-1]["code"] == "tool_limit",
                f"Unexpected terminal state {final['status']} {final['events'][-1]['code']}",
            )
            check(
                final["metrics"]["executions"] == final["limits"]["tools"], "Unexpected tool charge"
            )
        else:
            check(final["status"] == "completed" and final["decision"], "Restart did not complete")
        check(
            before["limits"] == final["limits"] and final["limits"]["tokens"] == 59000,
            "Changed limits",
        )
        check(final["events"][: before["seq"]] == before["events"], "Lost committed events")
        check(final["events"][before["seq"]]["kind"] == "redispatch", "Missing redispatch")
        check(prefix + remaining == final["events"], "Gap or duplicate after connection loss")
        with api.connection(f"{base}/events?after={final['seq']}") as response:
            check(response.status == 204, "Expected end of stream")
        detail = api.request("cases/" + cid)
        check(
            detail["completed_runs"] == ([] if exhaust else [rid])
            and detail["selected_run_id"] == (None if exhaust else rid)
            and len(detail["case"]["revisions"][0]["runs"]) == 1,
            "Run identity changed",
        )
        return {
            "run_id": rid,
            "fixture": fixture.name,
            "executions": final["metrics"]["executions"],
            "terminal_code": final["events"][-1]["code"],
            "disconnect_seq": len(prefix),
            "crash_seq": before["seq"],
            "replayed_events": len(remaining),
            "final_seq": final["seq"],
            "token_budget": final["limits"]["tokens"],
            "status": final["status"],
        }


def handoff(root):
    folder = root / "demo"
    result = subprocess.check_output(
        [*PYTHON, SCRIPTS / "workbench_demo.py", "--output", folder], cwd=root, env=ENV, timeout=60
    )
    ticket = json.loads(result)
    path = "cases/" + ticket["case_id"]
    left, right = ticket["left"], ticket["right"]
    with service(folder) as (api, _):
        detail = api.request(path)
        revisions = detail["case"]["revisions"]
        check(len(revisions) == 2 and revisions[1]["source_run_id"] == left, "Invalid handoff")
        check(len(revisions[1]["handoff"]["items"]) == 5, "Missing collection items")
        pair = path + f"/compare?left={left}&right={right}"
        comparison = api.request(pair)
        check(
            not comparison["comparable"] and "different_recording" in comparison["blockers"],
            "Unsafe sync",
        )
        counts = [sum(x["count"] for x in comparison[s]["anchors"]) for s in ("left", "right")]
        check(
            counts == [77, 81] and comparison["right"]["transform"] == "available",
            "Unexpected TF evidence",
        )
        log = f"runs/{left}/evidence/" + ticket["log"]
        original = api.request(log)
        check(original["sample"]["log_ns"] == "1992000000", "Incorrect log reference")
        target = (
            folder / "workbench.sqlite.assets" / revisions[0]["material"]["bundle_id"] / "tf.mcap"
        )
        saved = target.read_bytes()
        parked = target.with_suffix(".held")
        target.rename(parked)
        try:
            for endpoint in (pair, log, path + "/findings/" + left):
                check(
                    api.request(endpoint, status=500)["code"] == "corrupt_material",
                    "Missing material accepted",
                )
            check(
                api.request(path + "/findings/" + right) == comparison["right"],
                "Unrelated result changed",
            )
            target.write_bytes(saved[:-1] + bytes([saved[-1] ^ 1]))
            check(
                api.request(log, status=500)["code"] == "corrupt_material",
                "Changed material accepted",
            )
        finally:
            parked.replace(target)
        check(api.request(log) == original and api.request(pair) == comparison, "Restore mismatch")
        version_id = detail["case"]["version"]
        body = {
            "run_id": right,
            "action": "close",
            "actor": "synthetic",
            "reason": "recording only",
        }
        receipt = api.request(
            path + "/reviews", key="close", etag=version_id, data=body, status=201
        )
        check(
            api.request(path + "/reviews", key="close", etag=version_id, data=body, status=201)
            == receipt,
            "Duplicate review",
        )
        check(
            api.request(path + "/reviews", key="late", etag=version_id, data=body, status=412)[
                "code"
            ]
            == "stale_case",
            "Stale review was accepted",
        )
    with service(folder) as (api, _):
        detail = api.request(path)
        check(
            detail["workflow"] == "closed" and len(detail["case"]["reviews"]) == 2,
            "Closure lost on restart",
        )
        check(
            api.request("runs/" + right)["decision"] == comparison["right"]["decision"],
            "Verdict changed",
        )
        body.pop("action")
        body["reason"] = "inspect node-side query"
        api.request(path + "/reopen", key="reopen", etag=receipt["version"], data=body, status=201)
        check(api.request(path)["workflow"] == "review", "Reopen failed")
    return {
        **ticket,
        "records": counts,
        "review_actions": ["collect", "close", "reopen"],
        "capture_items": 5,
        "log_ns": original["sample"]["log_ns"],
        "sync_blockers": comparison["blockers"],
        "missing_blocked": True,
        "changed_blocked": True,
        "restore_verified": True,
        "decision": comparison["right"]["decision"],
    }


def capture_review(root):
    result = subprocess.run(
        [*PYTHON, SCRIPTS / "accept_capture.py", "--output", root / "field"],
        cwd=root,
        env=ENV,
        timeout=60,
        check=True,
        stdout=subprocess.PIPE,
    )
    facts = json.loads(result.stdout)
    folder = root / "field"
    receipt = json.loads((folder / "experiment.json").read_bytes())
    req = receipt["plan"]["request"]
    path = f"cases/{req['case_id']}/runs/{req['run_id']}/experiments"
    with service(folder) as (client, _):
        history = client.request(path)
        check(history["experiments"] == [receipt], "Cannot reopen experiment history")
        preview = client.request(f"{path}/preview?version={req['version']}&tick_ms=20")
        digest = preview["review"]["plan_sha256"]
        data = {"tick_ms": 20, "plan_sha256": digest}
        queued = client.request(
            path, key="web-approval", etag=req["version"], data=data, status=201
        )
        check(
            queued["status"] == "queued" and queued["attempts"] == 0, "Approval must not dispatch"
        )
        target = path + "/" + queued["experiment_id"]
        headers = {"If-Match": '"1"', "X-Plan-SHA256": digest}
        with client.connection(target + "/run", method="POST", headers=headers) as response:
            check(response.status == 200, "Operator dispatch failed")
            job = json.loads(response.read())
        check(job["status"] == "completed" and job["result"]["ticks"] == 41, "Wrong timing receipt")
        with client.connection(target + "/cancel", method="POST", headers=headers) as response:
            check(response.status == 412, "Stale experiment command not rejected")
        with client.connection(target + "/plot") as response:
            check(
                response.status == 200 and response.read().count(b"<polyline") == 2,
                "Missing timing plot",
            )
        with client.connection(target + "/report") as response:
            check(
                response.status == 200 and digest.encode() in response.read(),
                "Missing experiment report",
            )
        panel = client.request(target)
        check(panel["review"]["stage"] == "receipt", "No read-only tool summary")
        feedback = panel["feedback"]
        check(
            feedback["plan_sha256"] == digest
            and feedback["assessment"] == "supported"
            and feedback["anchor"]["event_ns"] == "1995000000"
            and feedback["adjusted_age_ns"] == "85000000"
            and feedback["stop"] == "await_operator"
            and not feedback["root_cause_verified"],
            "Invalid experiment feedback",
        )
        profile = panel["patterns"]
        check(
            profile["plan_sha256"] == digest
            and profile["stale_ticks"] == 25
            and len(profile["groups"]) == 1
            and profile["groups"][0]["pattern"] == "repeated_header"
            and profile["groups"][0]["first"]["offset_ns"] == "320000000",
            "Incorrect timing groups",
        )
        control = panel["comparison"]
        check(
            control["plan_sha256"] == digest
            and control["baseline"] == job["result"]
            and control["removed_ticks"] == 25
            and control["blackout"]["stale_ticks"] == 15
            and control["finding"] == "cleared",
            "Unexpected timing comparison",
        )
    fixtures = SCRIPTS.parent / "examples/regression"
    folder = root / "regression"
    completed = subprocess.run(
        [
            *PYTHON,
            "-c",
            "from nav2_triage.bootstrap import main; raise SystemExit(main())",
            "experiment",
            "regress",
            fixtures / "scans.json",
            "--baseline",
            fixtures / "dev27.json",
            "--prior",
            fixtures / "dev28-report.json",
            "--output",
            folder,
            "--json",
        ],
        cwd=root,
        env=ENV,
        timeout=90,
        check=True,
        stdout=subprocess.PIPE,
    )
    gate = json.loads(completed.stdout)
    check(
        gate["status"] == "passed"
        and len(gate["cases"]) == 6
        and gate["version"] == version("nav2-triage")
        and gate["reference_version"] == "0.1.0.dev27"
        and gate["reproduction"]["prior_version"] == "0.1.0.dev28"
        and gate == json.loads((folder / "report.json").read_bytes())
        and (folder / "junit.xml").is_file()
        and (folder / "index.html").is_file(),
        "Missing scan regression evidence",
    )
    bench = root / "simulation"
    subprocess.run(
        [
            *PYTHON,
            "-c",
            "from nav2_triage.bootstrap import main; raise SystemExit(main())",
            "experiment",
            "simulation-review",
            fixtures / "scans.json",
            fixtures / "simulation/captures.json",
            "--output",
            bench,
        ],
        cwd=root,
        env=ENV,
        timeout=45,
        check=True,
        stdout=subprocess.PIPE,
    )
    review = json.loads((bench / "review.json").read_bytes())
    check(
        review["origin"] == "synthetic"
        and review["scope"] == "recording_only"
        and review["status"] == "passed"
        and len(review["observations"]) == 8
        and all(len(o["probes"]) == 2 for o in review["observations"])
        and (bench / "index.html").is_file(),
        "Expected all 16 synthetic recording probes",
    )
    facts["simulation_review"] = {
        "origin": review["origin"],
        "recordings": 8,
        "probes": 16,
        "plan_sha256": review["plan_sha256"],
    }
    facts["timing_regression"] = {
        "prior_sha256": gate["reproduction"]["prior_sha256"],
        "scenarios": len(gate["cases"]),
        "reference": gate["reference_version"],
        "reference_sha256": gate["reference_sha256"],
        "suite_sha256": gate["suite_sha256"],
    }
    facts["experiment_http"] = {"ticks": 41, "stale_rejected": True, "plot_verified": True}
    return facts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    report = {
        "schema": "workbench-acceptance/v1",
        "build": version("nav2-triage"),
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "synthetic": True,
        "checks": [],
        "passed": False,
    }
    output = args.output / "acceptance.json"

    def save():
        tmp = output.with_suffix(".tmp")
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
        tmp.replace(output)

    save()
    with TemporaryDirectory(prefix="nt012-") as tmp:
        for name, test in [
            ("v2_rollback", lambda root: migration(root, 2)),
            ("v3_rollback", lambda root: migration(root, 3)),
            ("restart_and_sse", recovery),
            ("restart_at_limit", lambda root: recovery(root, exhaust=True)),
            ("handoff_and_restore", handoff),
            ("capture_review", capture_review),
        ]:
            start = monotonic()
            try:
                facts = test(Path(tmp))
            except Exception as exc:
                report["checks"].append(
                    {"name": name, "passed": False, "error": type(exc).__name__}
                )
                save()
                raise
            report["checks"].append(
                {
                    "name": name,
                    "passed": True,
                    "elapsed_ms": round((monotonic() - start) * 1000),
                    "facts": facts,
                }
            )
            save()
            print("PASS", name, flush=True)
    report.update(passed=True, finished_utc=datetime.now(UTC).isoformat())
    save()


if __name__ == "__main__":
    main()
