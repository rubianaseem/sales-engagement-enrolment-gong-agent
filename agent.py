"""Command line for the sales engagement enrolment agent. Local files and mock APIs only.

  python agent.py plan     [--now ISO] [--out outputs]          build a run from the sample exports
  python agent.py show     --run-dir DIR                         list artifacts and their SHA-256
  python agent.py approve  --run-dir DIR --artifact F --sha256 H --approver ID [--now ISO]
  python agent.py release  --run-dir DIR --artifact F [--now ISO]
  python agent.py execute  --run-dir DIR [--now ISO] [--simulate-429] [--simulate-lost-response] [--crash-after N]
  python agent.py verify   --run-dir DIR                         check the hash chains

There is no auto-approve option. `execute` only talks to in-process fake Outreach/Salesloft accounts.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from enrol_agent import approval, executor, sandbox
from enrol_agent.audit import verify
from enrol_agent.llm import get_client
from enrol_agent.mock_apis import FaultPlan
from enrol_agent.pipeline import load_config, load_inputs, run_plan
from enrol_agent.util import parse_dt, sha256_file, write_csv

ROOT = Path(__file__).resolve().parent


def _now(value):
    if value:
        dt = parse_dt(value)
        if dt is None:
            sys.exit(f"could not parse --now {value!r}")
        return dt
    return datetime.now(timezone.utc)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["plan", "show", "approve", "release", "execute", "verify"])
    ap.add_argument("--run-dir")
    ap.add_argument("--out", default=str(ROOT / "outputs"))
    ap.add_argument("--input-dir", default=str(ROOT))
    ap.add_argument("--now")
    ap.add_argument("--artifact")
    ap.add_argument("--sha256")
    ap.add_argument("--approver")
    ap.add_argument("--simulate-429", action="store_true")
    ap.add_argument("--simulate-lost-response", action="store_true")
    ap.add_argument("--crash-after", type=int, default=int(os.environ.get("ENROL_CRASH_AFTER") or 0) or None)
    a = ap.parse_args(argv)
    cfg = load_config()
    now = _now(a.now)
    try:
        if a.command == "plan":
            client = get_client()
            rd = run_plan(a.out, now, input_dir=a.input_dir, llm_client=client)
            print(f"run dir: {rd}")
            print(f"extraction: {'rules + Claude (validated)' if client else 'rules only (no ANTHROPIC_API_KEY)'}")
            print((rd / "brief.md").read_text())
        elif a.command == "show":
            m = approval.manifest(Path(a.run_dir))
            for name, art in m["artifacts"].items():
                print(f"{name:24} {art['sha256']}  {'APPROVABLE' if art['approvable'] else ''}")
        elif a.command == "approve":
            rec = approval.approve(a.run_dir, a.artifact, a.sha256, a.approver, now, cfg["approvers"], cfg["policy"])
            print(f"approved {a.artifact} by {rec['approver_name']} until {rec['expires_at']}")
        elif a.command == "release":
            out = approval.release(a.run_dir, a.artifact, now, cfg["policy"])
            print(f"released {out}")
        elif a.command == "execute":
            inputs, _ = load_inputs(a.input_dir)
            of = FaultPlan(call_faults={2: ("429", 30)} if a.simulate_429 else None,
                           write_faults={1: "lost_after_commit"} if a.simulate_lost_response else None)
            apis = sandbox.build(a.run_dir, inputs, cfg, outreach_faults=of)
            try:
                res = executor.execute(a.run_dir, {"outreach": apis["outreach"], "salesloft": apis["salesloft"]}, now,
                                       cfg["policy"], apis["clock"].sleep, fail_after_writes=a.crash_after)
            except executor.SimulatedCrash as exc:
                sandbox.save(a.run_dir, apis)
                print(f"SIMULATED CRASH: {exc}. Run execute again to resume.")
                return 3
            sandbox.save(a.run_dir, apis)
            write_csv(Path(a.run_dir) / "execution_report.csv", res["rows"], ["item_id", "provider", "sequence", "result"])
            print(json.dumps(res["counts"], indent=1))
            print(f"duplicate enrolments in mock accounts: {sandbox.duplicate_enrolments(apis)}")
            print(f"virtual seconds slept on Retry-After/backoff: {apis['clock'].slept:.1f}")
        elif a.command == "verify":
            for f in ("decision_trace.jsonl", "approvals.jsonl", "execution_ledger.jsonl"):
                p = Path(a.run_dir) / f
                if p.exists():
                    print(f"{f:26} {verify(p)}")
    except approval.ApprovalError as exc:
        print(f"REFUSED: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
