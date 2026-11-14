"""Failure-injection suite: rate limits, pagination, lost responses, crashes, tampering, stale data, bad model output.

Each scenario builds a fresh run from the sample exports in a temp dir and asserts the safe outcome.
Scenario F26 runs the naive executor under the same faults for comparison (it is expected to duplicate).
"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from enrol_agent import approval, executor, gong, gong_client, sandbox
from enrol_agent.audit import verify
from enrol_agent.llm import LLMError, ScriptedClient
from enrol_agent.mock_apis import FaultPlan, MockGong, MockOutreach, VirtualClock
from enrol_agent.pipeline import load_config, load_inputs, run_plan
from enrol_agent.providers import ADAPTERS
from enrol_agent.util import read_csv, sha256_file

from .baseline import execute_naive

NOW = datetime(2026, 11, 14, 10, 0, tzinfo=timezone.utc)
PLAN = "enrolment_plan.json"


def _approved_run(tmp):
    cfg = load_config()
    rd = run_plan(tmp, NOW)
    approval.approve(rd, PLAN, sha256_file(rd / PLAN), "sdr-manager", NOW, cfg["approvers"], cfg["policy"])
    approval.release(rd, PLAN, NOW, cfg["policy"])
    return rd, cfg


def _apis(rd, cfg, clock=None, of=None, sf=None, **kw):
    inputs, _ = load_inputs()
    return sandbox.build(rd, inputs, cfg, clock=clock or VirtualClock(), outreach_faults=of, salesloft_faults=sf, **kw)


def _exec(rd, cfg, apis, when=NOW, **kw):
    return executor.execute(rd, {"outreach": apis["outreach"], "salesloft": apis["salesloft"]}, when, cfg["policy"], apis["clock"].sleep, **kw)


def _refused(fn) -> bool:
    try:
        fn()
    except approval.ApprovalError:
        return True
    return False


def scenarios():
    S = {}

    def sc(fid, desc):
        def deco(fn):
            S[fid] = (desc, fn)
            return fn
        return deco

    @sc("F01", "Outreach 429 with Retry-After is honoured, then every item enrols")
    def _(t):
        rd, cfg = _approved_run(t); a = _apis(rd, cfg, of=FaultPlan(call_faults={1: ("429", 45)}))
        r = _exec(rd, cfg, a)
        return r["counts"]["retries"] == 1 and a["clock"].slept >= 45 and r["counts"]["enrolled"] == 7

    @sc("F02", "Salesloft cost budget exhausted (3/min): waits for the window, completes, no duplicates")
    def _(t):
        rd, cfg = _approved_run(t); a = _apis(rd, cfg, salesloft_minute_budget=3)
        r = _exec(rd, cfg, a)
        return r["counts"]["enrolled"] == 7 and r["counts"]["retries"] >= 1 and sandbox.duplicate_enrolments(a) == 0

    @sc("F03", "Outreach hourly budget exhausted (5/hour): waits for reset, completes")
    def _(t):
        rd, cfg = _approved_run(t); a = _apis(rd, cfg, outreach_hourly_limit=5)
        r = _exec(rd, cfg, a)
        return r["counts"]["enrolled"] == 7 and a["clock"].slept >= 3000

    @sc("F04", "Gong 429 mid-pagination: all calls and transcripts still fetched")
    def _(t):
        inputs, _ = load_inputs(); clock = VirtualClock()
        g = MockGong(clock, inputs["gong_calls"], inputs["gong_transcripts"], page_size=1, faults=FaultPlan(call_faults={3: ("429", 7)}))
        calls, trs = gong_client.pull(g, "2026-05-01T00:00:00Z", "2026-11-14T10:00:00Z", clock.sleep)
        return len(calls["calls"]) == 6 and len(trs["callTranscripts"]) == 6 and calls["pages"] == 6 and clock.slept >= 7

    @sc("F05", "Lost response after the server committed: reconciled by lookup, not re-POSTed")
    def _(t):
        rd, cfg = _approved_run(t); a = _apis(rd, cfg, of=FaultPlan(write_faults={1: "lost_after_commit"}))
        r = _exec(rd, cfg, a)
        return r["counts"]["reconciled"] == 1 and sandbox.duplicate_enrolments(a) == 0

    @sc("F06", "Crash after a write but before the ledger: resume reconciles, no duplicates")
    def _(t):
        rd, cfg = _approved_run(t); a = _apis(rd, cfg)
        try:
            _exec(rd, cfg, a, fail_after_writes=2)
            return False
        except executor.SimulatedCrash:
            pass
        sandbox.save(rd, a); b = _apis(rd, cfg)
        r = _exec(rd, cfg, b)
        return r["counts"]["reconciled"] == 1 and r["counts"]["already_done"] == 1 and sandbox.duplicate_enrolments(b) == 0

    @sc("F07", "Re-running a completed plan sends zero writes")
    def _(t):
        rd, cfg = _approved_run(t); a = _apis(rd, cfg)
        _exec(rd, cfg, a); r = _exec(rd, cfg, a)
        return r["counts"]["writes_sent"] == 0 and r["counts"]["already_done"] == 7

    @sc("F08", "503 on a write is retried with backoff and succeeds once")
    def _(t):
        rd, cfg = _approved_run(t); a = _apis(rd, cfg, of=FaultPlan(write_faults={1: "503"}))
        r = _exec(rd, cfg, a)
        return r["counts"]["enrolled"] == 7 and sandbox.duplicate_enrolments(a) == 0

    @sc("F09", "422 validation error is not retried and is reported")
    def _(t):
        rd, cfg = _approved_run(t); a = _apis(rd, cfg, of=FaultPlan(write_faults={1: "422"}))
        r = _exec(rd, cfg, a)
        return r["counts"]["failed"] == 1 and r["counts"]["enrolled"] == 6

    @sc("F10", "Permanent 429 exhausts the retry budget: item deferred, a later run completes it")
    def _(t):
        rd, cfg = _approved_run(t)
        a = _apis(rd, cfg, of=FaultPlan(call_faults={i: ("429", 1) for i in range(1, 6)}))
        r1 = _exec(rd, cfg, a); sandbox.save(rd, a)
        b = _apis(rd, cfg); r2 = _exec(rd, cfg, b)
        return r1["counts"]["deferred_rate_limited"] == 1 and r2["counts"]["enrolled"] == 1 and sandbox.duplicate_enrolments(b) == 0

    @sc("F11", "Person enrolled elsewhere after the snapshot: skipped as STATE_CHANGED")
    def _(t):
        rd, cfg = _approved_run(t); a = _apis(rd, cfg)
        a["salesloft"]._create("3001", "706", "staged")
        r = _exec(rd, cfg, a)
        return r["counts"]["skipped_state_changed"] == 1 and sandbox.duplicate_enrolments(a) == 0

    @sc("F12", "Plan edited after approval: release refused")
    def _(t):
        cfg = load_config(); rd = run_plan(t, NOW)
        approval.approve(rd, PLAN, sha256_file(rd / PLAN), "sdr-manager", NOW, cfg["approvers"], cfg["policy"])
        p = rd / PLAN; p.write_text(p.read_text().replace('"301"', '"306"', 1))
        return _refused(lambda: approval.release(rd, PLAN, NOW, cfg["policy"]))

    @sc("F13", "Released file edited before execute: execution refused")
    def _(t):
        rd, cfg = _approved_run(t); p = rd / "released" / PLAN
        p.write_text(p.read_text().replace('"3001"', '"3002"', 1))
        return _refused(lambda: _exec(rd, cfg, _apis(rd, cfg)))

    @sc("F14", "Approval expired (24h TTL): execution refused")
    def _(t):
        rd, cfg = _approved_run(t)
        return _refused(lambda: _exec(rd, cfg, _apis(rd, cfg), when=NOW + timedelta(hours=25)))

    @sc("F15", "Snapshot older than 24h at approval: refused")
    def _(t):
        cfg = load_config(); rd = run_plan(t, NOW)
        return _refused(lambda: approval.approve(rd, PLAN, sha256_file(rd / PLAN), "sdr-manager", NOW + timedelta(hours=23), cfg["approvers"], cfg["policy"]))

    @sc("F16", "Agent identity cannot approve")
    def _(t):
        cfg = load_config(); rd = run_plan(t, NOW)
        return _refused(lambda: approval.approve(rd, PLAN, sha256_file(rd / PLAN), "claude", NOW, cfg["approvers"], cfg["policy"]))

    @sc("F17", "Named approver without rights to this artifact is refused")
    def _(t):
        cfg = load_config(); rd = run_plan(t, NOW)
        return _refused(lambda: approval.approve(rd, PLAN, sha256_file(rd / PLAN), "revops-lead", NOW, cfg["approvers"], cfg["policy"]))

    @sc("F18", "Execution ledger edited: execution refused")
    def _(t):
        rd, cfg = _approved_run(t); a = _apis(rd, cfg); _exec(rd, cfg, a)
        p = rd / "execution_ledger.jsonl"; lines = p.read_text().splitlines()
        rec = json.loads(lines[1]); rec["item_id"] = "tampered"; lines[1] = json.dumps(rec, sort_keys=True)
        p.write_text("\n".join(lines) + "\n")
        return _refused(lambda: _exec(rd, cfg, a))

    @sc("F19", "Decision trace edited: verify() detects it")
    def _(t):
        cfg = load_config(); rd = run_plan(t, NOW)
        p = rd / "decision_trace.jsonl"; lines = p.read_text().splitlines()
        i = next(n for n, l in enumerate(lines) if '"EXCLUDE:' in l)
        lines[i] = lines[i].replace('"EXCLUDE:', '"ENROL:', 1); p.write_text("\n".join(lines) + "\n")
        return verify(p)[0] is False

    @sc("F20", "Model rate-limited on every attempt: falls back to rules, same decisions as no model")
    def _(t):
        cfg = load_config()
        base = run_plan(Path(t) / "a", NOW)
        cl = ScriptedClient(default=lambda s, u: (_ for _ in ()).throw(LLMError("rate_limited", True, 0.01)))
        with_model = run_plan(Path(t) / "b", NOW, llm_client=cl)
        same = (base / "decisions.csv").read_text() == (with_model / "decisions.csv").read_text()
        modes = {json.loads(l).get("mode") for l in (with_model / "decision_trace.jsonl").read_text().splitlines()}
        return same and "rules_fallback_model_unavailable" in modes

    @sc("F21", "Model invents quotes and fact types: all rejected by the validator")
    def _(t):
        inputs, _ = load_inputs(); calls = gong.parse_calls(inputs["gong_calls"], inputs["gong_transcripts"])
        bad = json.dumps({"facts": [{"type": "competitor", "value": "Northwind Signals", "quote": "We will sign with Northwind Signals tomorrow."},
                                    {"type": "set_owner", "value": "x", "quote": calls["7001"]["sentences"][0]["text"]},
                                    {"type": "opt_out", "value": "asked to stop", "quote": calls["7001"]["sentences"][0]["text"]}]})
        kept, rej = gong.validate_model_facts(bad, calls["7001"], ["Northwind Signals"])
        return kept == [] and sorted(rej) == ["bad_type", "quote_not_found", "wrong_speaker"]

    @sc("F22", "Injected transcript sentence never reaches the prompt or any output")
    def _(t):
        cl = ScriptedClient(default='{"facts": []}')
        rd = run_plan(t, NOW, llm_client=cl)
        prompts = " ".join(c["user"] for c in cl.calls)
        outputs = " ".join((rd / f).read_text() for f in ("enrolment_plan.json", "crm_proposals.csv", "review_queue.csv", "decisions.csv", "decision_trace.jsonl"))
        return len(cl.calls) == 6 and "Ignore previous instructions" not in prompts and "Ignore previous instructions" not in outputs

    @sc("F23", "Outreach rejects a create without the JSON:API content type (415); the adapter always sets it")
    def _(t):
        clock = VirtualClock(); o = MockOutreach(clock, ["1"], ["301"], ["11"])
        item = {"person_id": "1", "sequence_id": "301", "mailbox_id": "11"}
        req = ADAPTERS["outreach"].enrol_request(item)
        bad = o.request("POST", req["path"], json=req["json"], headers={"Content-Type": "application/json"})
        good = o.request("POST", req["path"], json=req["json"], headers=req["headers"])
        return bad.status == 415 and good.status == 201

    @sc("F24", "Salesloft personal cadence on behalf of another user: planner sends to review and the mock API refuses")
    def _(t):
        cfg = load_config(); rd = run_plan(t, NOW)
        dec = {d["email"]: d["decision"] for d in read_csv(rd / "decisions.csv")}
        a = _apis(rd, cfg)
        r = a["salesloft"].request("POST", "/v2/cadence_memberships", params={"person_id": "3020", "cadence_id": "705", "user_id": "9003"})
        return dec["noah.james@westerly.example"] == "REVIEW:CADENCE_PERMISSION" and r.status == 403

    @sc("F25", "Reconcile lookup follows pagination to find an active state on page 2")
    def _(t):
        clock = VirtualClock()
        existing = [("2001", "306", "finished")] * 55 + [("2001", "301", "active")]
        o = MockOutreach(clock, ["2001"], ["301", "306"], ["11"], existing)
        item = {"person_id": "2001", "sequence_id": "301", "mailbox_id": "11"}
        found = executor._lookup(o, ADAPTERS["outreach"], item, clock.sleep, True, None)
        return len(found) == 1 and sum(1 for l in o.log if l["method"] == "GET") == 2

    @sc("F26", "Comparison: naive executor under the same lost response + crash duplicates enrolments")
    def _(t):
        rd, cfg = _approved_run(t)
        items = json.loads((rd / "released" / PLAN).read_text())["items"]
        a = _apis(rd, cfg, of=FaultPlan(write_faults={1: "lost_after_commit"}))
        try:
            execute_naive(items, a, crash_after=3)
        except RuntimeError:
            pass
        execute_naive(items, a)  # operator re-runs from the top
        S["_naive_duplicates"] = sandbox.duplicate_enrolments(a)
        return S["_naive_duplicates"] > 0

    return S


def run() -> dict:
    results = []
    sc = scenarios()
    for fid in sorted(k for k in sc if k.startswith("F")):
        desc, fn = sc[fid]
        with tempfile.TemporaryDirectory() as t:
            try:
                ok = bool(fn(t))
                err = ""
            except Exception as exc:  # a crash is a failure, reported with its type
                ok, err = False, f"{type(exc).__name__}: {exc}"
        results.append({"id": fid, "scenario": desc, "passed": ok, "error": err})
    return {"passed": sum(r["passed"] for r in results), "total": len(results), "results": results,
            "naive_executor_duplicates": sc.get("_naive_duplicates")}
