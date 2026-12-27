"""Review invariants over real managed MCAP archives, with a deterministic job dispatcher."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from nav2_triage.adapters.storage.service_schema import DDL
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.reviews import Opinion, Submit, compare, submit
from nav2_triage.bootstrap import local_runtime
from nav2_triage.domain.cases import Assessment, Handoff

FIRST = Path(__file__).resolve().parents[2] / "examples/investigation/tf.json"
SECOND = FIRST.parents[1] / "transforms/covered.json"


def run(runtime, cid, key):
    queue = runtime.queue
    d = queue.detail(cid)
    queue.admit("start", d.current_revision_id, d.case.version, key, None)
    runtime.execute(queue.claim())
    current = queue.detail(cid)
    assert current.workflow == "review"
    return current.selected_run_id


def test_review_guard_and_replay(tmp_path):
    runtime = local_runtime(tmp_path / "local.sqlite")
    q = runtime.queue
    with q.owner(False):
        case = runtime.bench.create(FIRST, "Stop")
        cid = case.case_id
        rid = run(runtime, cid, "first")
        original = q.snapshot(rid)
        ref = runtime.bench.report(cid, rid, runtime.archive(None)).snapshot.evidence[0].evidence_id
        args = {"run_id": rid, "actor": "dispatcher", "reason": "needs more data"}
        with pytest.raises(InputError, match="References"):
            submit(
                runtime, cid, 2, "bad", Submit(action="dispute", evidence_ids=["a" * 64], **args)
            )
        with pytest.raises(InputError, match="reviewer"):
            submit(runtime, cid, 2, "bad", Submit(action="dispute", **args))
        dispute = Submit(action="dispute", evidence_ids=[ref], **args)
        first = submit(runtime, cid, 2, "op", dispute)
        assert q.detail(cid).workflow == "review"
        close = Submit(action="close", **args)
        with pytest.raises(InputError) as conflict:
            submit(runtime, cid, 2, "op", close)
        assert conflict.value.code == "key_conflict"
        with pytest.raises(InputError) as stale:
            submit(runtime, cid, 2, "late", close)
        assert stale.value.code == "stale_case"
        revision = case.revisions[0].revision_id
        queued = q.admit("start", revision, 3, "pending", None)
        with pytest.raises(InputError) as busy:
            submit(runtime, cid, 3, "late", close)
        assert busy.value.code == "case_busy"
        q.cancel_job(queued.job_id, "cancel")
        end = submit(runtime, cid, 3, "late", close)
        assert end.previous_version == first.version
        assert q.detail(cid).workflow == "closed"
        assert submit(runtime, cid, 2, "op", dispute) == first
        with pytest.raises(InputError, match="Reopen"):
            q.admit("start", revision, 4, "retry", None)
        with pytest.raises(InputError, match="Reopen"):
            runtime.bench.append(cid, 4, SECOND, relation="supplement", reason="new")
        assert q.snapshot(rid) == original
    with q.owner(False):
        assert runtime.bench.repository.recent(1).cases[0].workflow == "closed"
        submit(runtime, cid, 4, "open", Opinion(**args))
        other = run(runtime, cid, "repeat")
        assert compare(runtime, cid, rid, other).comparable
        with pytest.raises(InputError, match="latest completed"):
            submit(runtime, cid, 6, "old", close)
        assert q.detail(cid).case.version == 6


def test_handoff_evidence_and_trial_boundaries(tmp_path):
    runtime = local_runtime(tmp_path / "local.sqlite")
    with runtime.queue.owner(False):
        cid = runtime.bench.create(FIRST, "Stop").case_id
        rid = run(runtime, cid, "a")
        collect = Submit(run_id=rid, actor="A", action="collect", reason="TF missing")
        request = submit(runtime, cid, 2, "request", collect)
        manifest = json.loads(FIRST.read_text(encoding="utf8"))
        manifest["deployment"]["software_version"] = "test-2.1"
        source = tmp_path / "variant.json"
        source.write_text(json.dumps(manifest), encoding="utf8")
        (tmp_path / "tf.mcap").write_bytes(FIRST.with_suffix(".mcap").read_bytes())

        def attach(relation, status):
            items = tuple(
                Assessment(item=i, status=status, reason="check trace")
                for i in range(len(request.plan.streams))
            )
            return runtime.bench.append(
                cid,
                3,
                source,
                relation=relation,
                source_run_id=rid,
                reason="repeat",
                handoff=Handoff(actor="B", review_version=3, items=items),
            )

        with pytest.raises(InputError) as missing:
            attach("supplement", "covered")
        assert missing.value.code == "unverified_coverage"
        with pytest.raises(InputError, match="relation"):
            attach("reproduction", "covered")
        attach("reproduction", "incomparable")
        assert runtime.queue.detail(cid).workflow == "investigate"
        new = run(runtime, cid, "b")
        pair = compare(runtime, cid, new, rid)
        assert pair.blockers == ("separate_trial",)
        assert pair.left.software_version == "test-2.1"
        assert pair.right.reviews == (request,)
        foreign = runtime.bench.create(SECOND, "Other")
        other = run(runtime, foreign.case_id, "c")
        with pytest.raises(InputError, match="different completed"):
            compare(runtime, cid, rid, other)


def test_existing_v3_requires_verified_backup(tmp_path):
    path = tmp_path / "existing.sqlite"
    runtime = local_runtime(path)
    case = runtime.bench.create(FIRST, "Legacy")
    with closing(sqlite3.connect(path)) as db:
        for sql in DDL:
            db.execute(sql)
        db.execute("PRAGMA user_version=3")
        db.commit()
    with pytest.raises(StoreError), runtime.queue.owner(False):
        pytest.fail("Legacy workspace opened without upgrade")
    with runtime.queue.owner(True):
        assert runtime.queue.detail(case.case_id).case == case
    with closing(sqlite3.connect(str(path) + ".v3.bak")) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (3,)
        assert db.execute("SELECT case_id FROM cases").fetchone() == (case.case_id,)
