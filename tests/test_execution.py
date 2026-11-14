import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from enrol_agent import approval, executor, sandbox
from enrol_agent.mock_apis import FaultPlan, VirtualClock
from enrol_agent.pipeline import load_inputs, run_plan
from enrol_agent.providers import ADAPTERS
from enrol_agent.util import sha256_file

from .helpers import CFG, NOW

PLAN = "enrolment_plan.json"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.rd = run_plan(self.tmp.name, NOW)
        self.inputs, _ = load_inputs()

    def tearDown(self):
        self.tmp.cleanup()

    def approve_release(self):
        approval.approve(self.rd, PLAN, sha256_file(self.rd / PLAN), "sdr-manager", NOW, CFG["approvers"], CFG["policy"])
        approval.release(self.rd, PLAN, NOW, CFG["policy"])

    def apis(self, **kw):
        return sandbox.build(self.rd, self.inputs, CFG, clock=VirtualClock(), **kw)

    def run_exec(self, a, when=NOW, **kw):
        return executor.execute(self.rd, {"outreach": a["outreach"], "salesloft": a["salesloft"]}, when, CFG["policy"], a["clock"].sleep, **kw)


class TestAdapters(unittest.TestCase):
    def test_outreach_sequence_state_shape(self):
        req = ADAPTERS["outreach"].enrol_request({"person_id": "1", "sequence_id": "2", "mailbox_id": "3"})
        self.assertEqual(req["path"], "/api/v2/sequenceStates")
        self.assertEqual(req["headers"]["Content-Type"], "application/vnd.api+json")
        rel = req["json"]["data"]["relationships"]
        self.assertEqual(req["json"]["data"]["type"], "sequenceState")
        self.assertEqual({k: v["data"]["type"] for k, v in rel.items()}, {"prospect": "prospect", "sequence": "sequence", "mailbox": "mailbox"})

    def test_salesloft_query_params(self):
        req = ADAPTERS["salesloft"].enrol_request({"person_id": "1", "sequence_id": "2", "user_id": "3"})
        self.assertEqual((req["method"], req["path"]), ("POST", "/v2/cadence_memberships"))
        self.assertEqual(req["params"], {"person_id": "1", "cadence_id": "2", "user_id": "3"})
        self.assertNotIn("json", req)


class TestApproval(Base):
    def test_no_release_without_approval_and_agent_refused(self):
        with self.assertRaises(approval.ApprovalError):
            approval.release(self.rd, PLAN, NOW, CFG["policy"])
        with self.assertRaises(approval.ApprovalError):
            approval.approve(self.rd, PLAN, sha256_file(self.rd / PLAN), "enrol-agent", NOW, CFG["approvers"], CFG["policy"])

    def test_one_byte_change_voids_approval(self):
        approval.approve(self.rd, PLAN, sha256_file(self.rd / PLAN), "rubia", NOW, CFG["approvers"], CFG["policy"])
        p = self.rd / PLAN
        p.write_bytes(p.read_bytes() + b" ")
        with self.assertRaises(approval.ApprovalError):
            approval.release(self.rd, PLAN, NOW, CFG["policy"])

    def test_non_approvable_artifact(self):
        with self.assertRaises(approval.ApprovalError):
            approval.approve(self.rd, "decisions.csv", sha256_file(self.rd / "decisions.csv"), "rubia", NOW, CFG["approvers"], CFG["policy"])


class TestExecutor(Base):
    def test_execute_then_rerun_is_idempotent(self):
        self.approve_release()
        a = self.apis()
        r1 = self.run_exec(a)
        r2 = self.run_exec(a)
        self.assertEqual(r1["counts"]["enrolled"], 7)
        self.assertEqual(r2["counts"]["writes_sent"], 0)
        self.assertEqual(sandbox.duplicate_enrolments(a), 0)

    def test_lost_response_reconciled(self):
        self.approve_release()
        a = self.apis(outreach_faults=FaultPlan(write_faults={1: "lost_after_commit"}))
        r = self.run_exec(a)
        self.assertEqual(r["counts"]["reconciled"], 1)
        self.assertEqual(sandbox.duplicate_enrolments(a), 0)

    def test_crash_and_resume_across_processes(self):
        self.approve_release()
        a = self.apis()
        with self.assertRaises(executor.SimulatedCrash):
            self.run_exec(a, fail_after_writes=4)
        sandbox.save(self.rd, a)
        b = self.apis()
        r = self.run_exec(b)
        self.assertEqual(r["counts"]["already_done"] + r["counts"]["reconciled"] + r["counts"]["enrolled"], 7)
        self.assertEqual(sandbox.duplicate_enrolments(b), 0)

    def test_stale_snapshot_refused_at_execute(self):
        self.approve_release()
        m = json.loads((self.rd / "manifest.json").read_text())
        m["exported_at"] = "2026-11-12T00:00:00Z"
        (self.rd / "manifest.json").write_text(json.dumps(m))
        with self.assertRaises(approval.ApprovalError):
            self.run_exec(self.apis())

    def test_expired_approval_refused(self):
        self.approve_release()
        with self.assertRaises(approval.ApprovalError):
            self.run_exec(self.apis(), when=NOW + timedelta(hours=24, minutes=1))


if __name__ == "__main__":
    unittest.main()
