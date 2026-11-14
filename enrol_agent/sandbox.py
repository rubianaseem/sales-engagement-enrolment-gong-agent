"""Builds the local mock Outreach/Salesloft accounts for a run and persists their state between CLI calls.

The fake accounts are seeded from the same synthetic exports the plan used, so a re-run of `execute`
(or a resume after a simulated crash) sees what the previous process wrote.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

from .mock_apis import FaultPlan, MockOutreach, MockSalesloft, VirtualClock
from .util import norm_email

STATE_FILE = "mock_accounts_state.json"


def _seed(inputs: dict, cfg: dict):
    contacts = inputs["contacts"]
    prospects = {c["outreach_prospect_id"] for c in contacts if c.get("outreach_prospect_id")}
    people = {c["salesloft_person_id"] for c in contacts if c.get("salesloft_person_id")}
    seqs = {str(p["outreach"]["sequence_id"]) for p in cfg["sequences"]["plays"].values() if "outreach" in p}
    cads = {str(p["salesloft"]["cadence_id"]): p["salesloft"] for p in cfg["sequences"]["plays"].values() if "salesloft" in p}
    mailboxes = {o["outreach_mailbox_id"] for o in inputs["owners"] if o.get("outreach_mailbox_id")}
    users = {o["salesloft_user_id"] for o in inputs["owners"] if o.get("salesloft_user_id")}
    by_email = {norm_email(c["email"]): c for c in contacts}
    o_exist, s_exist = [], []
    for m in inputs["memberships"]:
        c = by_email.get(norm_email(m["email"]))
        if not c:
            continue
        if m["provider"] == "outreach" and c.get("outreach_prospect_id"):
            o_exist.append((c["outreach_prospect_id"], "306", m["state"]))
        if m["provider"] == "salesloft" and c.get("salesloft_person_id"):
            s_exist.append((c["salesloft_person_id"], "706", m["state"]))
    return prospects, people, seqs, cads, mailboxes, users, o_exist, s_exist


def build(run_dir, inputs: dict, cfg: dict, clock: VirtualClock | None = None, outreach_faults=None, salesloft_faults=None,
          outreach_hourly_limit=10_000, salesloft_minute_budget=600) -> dict:
    clock = clock or VirtualClock()
    prospects, people, seqs, cads, mailboxes, users, o_exist, s_exist = _seed(inputs, cfg)
    o = MockOutreach(clock, prospects, seqs, mailboxes, o_exist, hourly_limit=outreach_hourly_limit, faults=outreach_faults or FaultPlan())
    s = MockSalesloft(clock, people, cads, users, s_exist, minute_budget=salesloft_minute_budget, faults=salesloft_faults or FaultPlan())
    p = Path(run_dir) / STATE_FILE
    if p.exists():
        st = json.loads(p.read_text())
        o.states, s.memberships = st["outreach_states"], st["salesloft_memberships"]
        o._ids = itertools.count(st["outreach_next_id"])
        s._ids = itertools.count(st["salesloft_next_id"])
    return {"outreach": o, "salesloft": s, "clock": clock}


def save(run_dir, apis: dict) -> None:
    o, s = apis["outreach"], apis["salesloft"]
    nxt_o = max([r["id"] for r in o.states], default=1000) + 1
    nxt_s = max([r["id"] for r in s.memberships], default=5000) + 1
    o._ids, s._ids = itertools.count(nxt_o), itertools.count(nxt_s)
    (Path(run_dir) / STATE_FILE).write_text(json.dumps({"outreach_states": o.states, "salesloft_memberships": s.memberships,
                                                        "outreach_next_id": nxt_o, "salesloft_next_id": nxt_s}, indent=1))


def duplicate_enrolments(apis: dict) -> int:
    """Active memberships beyond one per person, across all sequences/cadences in each fake account."""
    dup = 0
    o, s = apis["outreach"], apis["salesloft"]
    per = {}
    for r in o.states:
        if r["attributes"]["state"] in ("pending", "active", "paused"):
            k = ("o", r["relationships"]["prospect"]["data"]["id"])
            per[k] = per.get(k, 0) + 1
    for m in s.memberships:
        if m["currently_on_cadence"]:
            k = ("s", m["person"]["id"])
            per[k] = per.get(k, 0) + 1
    for v in per.values():
        dup += max(0, v - 1)
    return dup
