"""Mock executor: applies a RELEASED enrolment plan to in-process fake Outreach/Salesloft APIs.

Order of checks before any write:
  1. released/enrolment_plan.json exists, its SHA-256 equals the latest approval, approval not expired,
     approvals log chain intact.
  2. Snapshot not older than snapshot_max_age_hours (stale-snapshot refusal for the whole run).
  3. Per item: ledger says done -> skip. Ledger says intent (crash or lost response last time) -> reconcile
     by lookup before anything else. Otherwise a live pre-check: if the person is now active on ANY
     sequence/cadence, skip as STATE_CHANGED (the snapshot was right then, wrong now).
  4. Write intent to the fsync'd, hash-chained ledger, send the create, then write done.
Lost responses are reconciled by lookup, never blindly re-POSTed. Rate limits honour Retry-After.
This module never talks to a network. Pointing it at real APIs would need a reviewed client and the
same gates; that is out of scope by design.
"""
from __future__ import annotations

import json
from pathlib import Path

from .approval import ApprovalError, current_approval, manifest, snapshot_age_hours
from .audit import AuditLog, verify
from .http import ConnectionLost, RetryBudgetExceeded, send
from .providers import ADAPTERS
from .util import sha256_bytes, sha256_file

PLAN = "enrolment_plan.json"


class SimulatedCrash(Exception):
    pass


def _ledger_state(path: Path) -> dict:
    state = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("key"):
                    state[r["key"]] = r["event"]
    return state


def _lookup(api, adapter, item, sleep, any_sequence, on_retry):
    found, page = [], 0
    while True:
        resp = send(api, adapter.lookup_request(item, any_sequence=any_sequence, page=page), sleep, on_retry=on_retry)
        if resp.status != 200:
            raise RetryBudgetExceeded(resp)
        rows, nxt = adapter.parse_lookup(resp.json, item)
        found.extend(rows)
        if not nxt:
            return found
        page += 1


def execute(run_dir, apis: dict, now, policy: dict, sleep, fail_after_writes: int | None = None) -> dict:
    run_dir = Path(run_dir)
    m = manifest(run_dir)
    released = run_dir / "released" / PLAN
    if not released.exists():
        raise ApprovalError("enrolment_plan.json has not been released; approve and release it first")
    appr = current_approval(run_dir, PLAN, now)
    plan_sha = sha256_file(released)
    if plan_sha != appr["sha256"]:
        raise ApprovalError("released plan does not match the approved hash; approval is void")
    age = snapshot_age_hours(m, now)
    if age is None or age > policy["snapshot_max_age_hours"]:
        raise ApprovalError(f"snapshot is {age} hours old (limit {policy['snapshot_max_age_hours']}); refusing to execute")
    ledger_path = run_dir / "execution_ledger.jsonl"
    if ledger_path.exists():
        ok, why = verify(ledger_path)
        if not ok:
            raise ApprovalError(f"execution ledger failed verification: {why}")
    ledger = AuditLog(ledger_path, clock=lambda: now)
    state = _ledger_state(ledger_path)
    plan = json.loads(released.read_text())
    counts = {"enrolled": 0, "reconciled": 0, "already_done": 0, "skipped_state_changed": 0, "failed": 0,
              "deferred_rate_limited": 0, "retries": 0, "writes_sent": 0}
    rows = []

    def on_retry(info):
        counts["retries"] += 1
        ledger.append({"event": "retry", **info})

    writes_this_run = 0
    for item in plan["items"]:
        adapter, api = ADAPTERS[item["provider"]], apis[item["provider"]]
        key = sha256_bytes(f"{plan_sha}:{item['item_id']}".encode())[:32]
        prev = state.get(key)
        result = None
        try:
            if prev == "done":
                counts["already_done"] += 1
                result = "already_done"
            else:
                if prev in ("intent", "lost_response", "deferred"):
                    same = _lookup(api, adapter, item, sleep, False, on_retry)
                    if same:
                        ledger.append({"event": "done", "key": key, "item_id": item["item_id"], "how": "reconciled", "provider_id": same[0]["id"]})
                        counts["reconciled"] += 1
                        result = "reconciled"
                if result is None:
                    live = _lookup(api, adapter, item, sleep, True, on_retry)
                    if live:
                        ledger.append({"event": "skipped", "key": key, "item_id": item["item_id"], "why": "STATE_CHANGED"})
                        counts["skipped_state_changed"] += 1
                        result = "skipped_state_changed"
                if result is None:
                    ledger.append({"event": "intent", "key": key, "item_id": item["item_id"], "provider": item["provider"]})
                    for _ in range(3):
                        counts["writes_sent"] += 1
                        try:
                            resp = send(api, adapter.enrol_request(item), sleep, on_retry=on_retry)
                        except ConnectionLost:
                            ledger.append({"event": "lost_response", "key": key, "item_id": item["item_id"]})
                            same = _lookup(api, adapter, item, sleep, False, on_retry)
                            if same:
                                ledger.append({"event": "done", "key": key, "item_id": item["item_id"], "how": "reconciled_after_lost_response", "provider_id": same[0]["id"]})
                                counts["reconciled"] += 1
                                result = "reconciled"
                                break
                            continue
                        if 200 <= resp.status < 300:
                            writes_this_run += 1
                            if fail_after_writes is not None and writes_this_run >= fail_after_writes:
                                raise SimulatedCrash(f"crash after write {writes_this_run}, before the ledger recorded it")
                            ledger.append({"event": "done", "key": key, "item_id": item["item_id"], "how": "created", "provider_id": adapter.parse_create(resp.json)})
                            counts["enrolled"] += 1
                            result = "enrolled"
                        else:
                            ledger.append({"event": "failed", "key": key, "item_id": item["item_id"], "status": resp.status})
                            counts["failed"] += 1
                            result = f"failed_{resp.status}"
                        break
                    if result is None:
                        counts["failed"] += 1
                        result = "failed_unreconciled"
        except RetryBudgetExceeded as exc:
            ledger.append({"event": "deferred", "key": key, "item_id": item["item_id"], "status": exc.last.status})
            counts["deferred_rate_limited"] += 1
            result = "deferred_rate_limited"
        rows.append({"item_id": item["item_id"], "provider": item["provider"], "sequence": item["sequence_name"], "result": result})
    return {"counts": counts, "rows": rows, "plan_sha256": plan_sha}
