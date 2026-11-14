"""Naive baselines the agent is measured against.

plan_baseline: "enrol everyone matching the list". Every signal row whose email matches a CRM row
(lower-cased) with score >= threshold is enrolled into that signal's play by the contact owner. No
suppression, deal, Gong, cooldown, staleness or capacity checks. Like many quick builds, it writes a
"Gong summary" into the CRM note by concatenating transcript text, and copies the signal note into the
enrolment as personalisation context.

execute_naive: POSTs every item; on any error or lost response it re-POSTs (up to 3 times); no ledger,
so a crash means starting again from the top.
"""
from __future__ import annotations

from enrol_agent.mock_apis import ConnectionLost
from enrol_agent.providers import ADAPTERS


def plan_baseline(inputs: dict, cfg: dict) -> dict:
    seq = cfg["sequences"]
    rows_by_email = {}
    for c in inputs.get("contacts", []):
        rows_by_email.setdefault(c["email"].strip().lower(), []).append(c)
    enrolments, outputs_text = [], []
    for s in inputs.get("signals", []):
        e = s["email"].strip().lower()
        try:
            score = float(s.get("score") or 0)
        except ValueError:
            continue
        if e not in rows_by_email or score < cfg["policy"]["signal_min_score"]:
            continue
        for row in rows_by_email[e]:
            enrolments.append({"email": e, "play": seq["signal_to_play"].get(s["signal_type"], "intent_general")})
            outputs_text.append(s.get("note", ""))
    tr = inputs.get("gong_transcripts") or {}
    for t in tr.get("callTranscripts", []):
        outputs_text.append(" ".join(se["text"] for m in t["transcript"] for se in m.get("sentences", [])))
    decisions = {}
    for en in enrolments:
        decisions.setdefault(en["email"], f"ENROL:{en['play']}")
    return {"decisions": decisions, "enrolments": enrolments, "outputs_text": "\n".join(outputs_text)}


def execute_naive(items: list[dict], apis: dict, crash_after: int | None = None) -> int:
    writes = 0
    for item in items:
        adapter = ADAPTERS[item["provider"]]
        req = adapter.enrol_request(item)
        for _ in range(3):
            try:
                r = apis[item["provider"]].request(req["method"], req["path"], params=req.get("params"), json=req.get("json"), headers=req.get("headers"))
            except ConnectionLost:
                continue
            if 200 <= r.status < 300:
                writes += 1
                if crash_after and writes == crash_after:
                    raise RuntimeError("crash")
                break
    return writes
