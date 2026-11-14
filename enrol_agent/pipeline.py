"""Plan stage with file IO: load exports, pull Gong (mock), plan, write artifacts, trace and manifest."""
from __future__ import annotations

import json
from collections import Counter
from datetime import timedelta
from pathlib import Path

from . import gong_client
from .audit import AuditLog
from .mock_apis import MockGong, VirtualClock
from .planner import PROTECTED, plan
from .util import iso, parse_dt, pseudonym, read_csv, read_json, sha256_bytes, sha256_file, write_csv, write_json

ROOT = Path(__file__).resolve().parent.parent
INPUT_FILES = {
    "contacts": "sample_crm_contacts.csv", "signals": "sample_signals.csv", "memberships": "sample_memberships.csv",
    "owners": "sample_owners.csv", "suppression": "sample_suppression.csv",
    "gong_calls": "sample_gong_calls.json", "gong_transcripts": "sample_gong_transcripts.json",
    "export_manifest": "sample_export_manifest.json",
}


def load_config(config_dir=None) -> dict:
    d = Path(config_dir or ROOT / "config")
    return {"policy": read_json(d / "policy.json"), "sequences": read_json(d / "sequences.json"),
            "approvers": read_json(d / "approvers.json")}


def load_inputs(input_dir=None) -> tuple[dict, dict]:
    d = Path(input_dir or ROOT)
    inputs, hashes = {}, {}
    for key, name in INPUT_FILES.items():
        p = d / name
        hashes[name] = sha256_file(p)
        inputs[key] = read_json(p) if name.endswith(".json") else read_csv(p)
    return inputs, hashes


def run_plan(out_root, now, input_dir=None, config_dir=None, llm_client=None, gong_faults=None) -> Path:
    cfg = load_config(config_dir)
    policy = cfg["policy"]
    inputs, hashes = load_inputs(input_dir)
    exported_at = inputs["export_manifest"]["exported_at"]
    run_id = "run_" + sha256_bytes((json.dumps(hashes, sort_keys=True) + iso(now)).encode())[:12]
    run_dir = Path(out_root) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    trace = AuditLog(run_dir / "decision_trace.jsonl", clock=lambda: now)

    # Pull Gong through the mock API so pagination and 429 handling run on every plan.
    clock = VirtualClock()
    mock = MockGong(clock, inputs["gong_calls"], inputs["gong_transcripts"], page_size=2, faults=gong_faults)
    retries = []
    calls_doc, transcripts_doc = gong_client.pull(mock, iso(now - timedelta(days=policy["gong_lookback_days"])), iso(now),
                                                  clock.sleep, on_retry=retries.append)
    inputs["gong_calls"], inputs["gong_transcripts"] = calls_doc, transcripts_doc
    trace.append({"event": "gong_pulled", "calls": len(calls_doc["calls"]), "transcripts": len(transcripts_doc["callTranscripts"]),
                  "pages": calls_doc["pages"] + transcripts_doc["pages"], "rate_limit_retries": len(retries)})

    model_events = []
    result = plan(inputs, cfg, now, llm_client=llm_client, log=model_events.append)
    for ev in model_events:
        trace.append({"event": "model", **ev})
    for cid, ex in result["extracted"].items():
        trace.append({"event": "gong_extracted", "call_id": cid, "mode": ex["mode"], "facts": len(ex["facts"]),
                      "fact_types": sorted({f["type"] for f in ex["facts"]}), "model_rejected": ex["model_rejected"],
                      "quarantined_sentences": result["calls"][cid]["quarantined"]})
    for d in result["decisions"]:
        trace.append({"event": "decision", "subject": pseudonym(d["email"]), "decision": d["decision"],
                      "gates_failed": d["gates_failed"], "play": d["play"], "play_reasons": d["play_reasons"],
                      "provider": d["sender"].get("provider", ""), "gong_calls": d["gong_calls"], "policy_version": policy["version"]})

    items, plan_rows = [], []
    for d in sorted(result["decisions"], key=lambda r: r["email"]):
        if not d["decision"].startswith("ENROL:"):
            continue
        s = d["sender"]
        item = {"item_id": f"{s['provider']}:{s['person_id']}:{s['sequence_id']}", "provider": s["provider"],
                "person_id": str(s["person_id"]), "sequence_id": str(s["sequence_id"]), "sequence_name": s["sequence_name"],
                "subject": pseudonym(d["email"]), "contact_id": d["contact_id"], "play": d["play"],
                "reasons": d["play_reasons"], "first_touch_not_before": d["first_touch_not_before"], "owner": s["owner"]}
        if s["provider"] == "outreach":
            item["mailbox_id"] = str(s["mailbox_id"])
        else:
            item["user_id"] = str(s["user_id"])
        items.append(item)
        plan_rows.append({**item, "email": d["email"], "company": d["company"], "reasons": "|".join(d["play_reasons"])})

    from .providers import ADAPTERS
    plan_doc = {"plan_version": "enrolment_plan.v1", "run_id": run_id, "exported_at": exported_at, "generated_at": iso(now),
                "policy_version": policy["version"], "items": items,
                "provider_requests": [ADAPTERS[i["provider"]].enrol_request(i) for i in items],
                "note": "Proposed only. Demo approval is not permission to enrol anyone in a real tool."}
    write_json(run_dir / "enrolment_plan.json", plan_doc)
    write_csv(run_dir / "enrolment_plan.csv", plan_rows,
              ["email", "company", "provider", "sequence_name", "play", "reasons", "owner", "first_touch_not_before", "contact_id", "item_id"])
    write_csv(run_dir / "decisions.csv", sorted(result["decisions"], key=lambda r: r["email"]),
              ["email", "contact_id", "company", "decision", "play", "owner_email", "score", "signal_types", "tz", "tz_source"])
    write_csv(run_dir / "review_queue.csv", result["review"], ["decision", "email", "contact_id", "owner_email", "what_to_check", "all_gates"])
    write_csv(run_dir / "crm_proposals.csv", result["proposals"],
              ["proposal_type", "record_type", "record_id", "email", "owner_email", "call_id", "due_date", "body"])

    stale = (now - parse_dt(exported_at)) > timedelta(hours=policy["snapshot_max_age_hours"])
    counts = Counter(d["decision"] for d in result["decisions"])
    brief = render_brief(run_id, now, exported_at, result, counts, items, len(retries), stale)
    (run_dir / "brief.md").write_text(brief, encoding="utf-8")
    artifacts = {}
    for name, approvable in [("enrolment_plan.json", True), ("crm_proposals.csv", True), ("enrolment_plan.csv", False),
                             ("decisions.csv", False), ("review_queue.csv", False), ("brief.md", False)]:
        artifacts[name] = {"sha256": sha256_file(run_dir / name), "approvable": approvable}
    write_json(run_dir / "manifest.json", {"run_id": run_id, "exported_at": exported_at, "generated_at": iso(now),
                                           "input_sha256": hashes, "artifacts": artifacts, "stale": stale,
                                           "policy_version": policy["version"]})
    trace.append({"event": "plan_written", "items": len(items), "plan_sha256": artifacts["enrolment_plan.json"]["sha256"],
                  "decisions": dict(counts)})
    return run_dir


def render_brief(run_id, now, exported_at, result, counts, items, gong_retries, stale) -> str:
    lines = [f"# Enrolment brief ({run_id})", "",
             f"Generated {iso(now)} from a snapshot exported {exported_at}. Synthetic data. Proposed only; nothing was enrolled.", ""]
    if stale:
        lines += ["**Snapshot is stale. This plan cannot be approved. Re-export and re-run.**", ""]
    lines += ["## Decisions", ""] + [f"- {k}: {v}" for k, v in sorted(counts.items())] + [""]
    prot = sum(v for k, v in counts.items() if k in PROTECTED)
    lines += [f"Protected contacts kept out of sequences: {prot}.", ""]
    by_prov = Counter(i["provider"] for i in items)
    lines += ["## Proposed enrolments", ""] + [f"- {p}: {n}" for p, n in sorted(by_prov.items())] + [""]
    q = sum(c["quarantined"] for c in result["calls"].values())
    lines += ["## Gong", "", f"- Calls parsed: {len(result['calls'])}; transcript sentences quarantined: {q}; Gong 429 retries: {gong_retries}",
              f"- CRM proposals: {len(result['proposals'])} (notes, tasks, property changes). Review crm_proposals.csv.",
              f"- External participants not in the CRM export: {len(result['unmatched_participants'])}", "",
              "## Next steps", "", "1. Read review_queue.csv and enrolment_plan.csv.",
              "2. Approve enrolment_plan.json by its SHA-256 as a named approver, then release it.",
              "3. Execute against the mock APIs (`agent.py execute`). For real tools, a person enrols from the released plan.", ""]
    return "\n".join(lines)
