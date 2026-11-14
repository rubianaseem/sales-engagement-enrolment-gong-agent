"""Plan stage: normalise and dedupe inputs, run deterministic gates, choose a sequence/cadence, propose CRM follow-ups.

plan() is a pure function over in-memory inputs so the eval harness can run hundreds of cases without
files. pipeline.py wraps it with file IO, the manifest and the trace.

Decision codes are "<ACTION>:<REASON>" where ACTION is ENROL, EXCLUDE, HOLD, REVIEW, WAITLIST or NO_ACTION.
The first failing gate decides; every failed gate is still recorded in `gates_failed`.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import gong, untrusted
from .util import iso, norm_email, parse_dt, truthy

PROTECTED = {"EXCLUDE:SUPPRESSED", "EXCLUDE:BOUNCED", "EXCLUDE:CUSTOMER", "HOLD:OPEN_DEAL", "HOLD:RECENT_CONVERSATION",
             "EXCLUDE:DEFER_REQUESTED"}


# ---------------------------------------------------------------- ingest and identity

def merge_contacts(rows: list[dict]) -> tuple[dict, list[dict]]:
    """Group CRM rows by normalised email. Duplicates merge with the most restrictive flags.

    Returns ({email: contact}, data_notes). A conflict in owner between duplicate rows is kept
    so the gate can send it to review instead of picking one.
    """
    groups: dict[str, list[dict]] = {}
    notes = []
    for r in rows:
        e = norm_email(r.get("email", ""))
        if not e or "@" not in e:
            notes.append({"type": "invalid_email", "contact_id": r.get("contact_id", "")})
            continue
        groups.setdefault(e, []).append(r)
    merged = {}
    for e, rs in groups.items():
        rs = sorted(rs, key=lambda r: parse_dt(r.get("updated_at")) or datetime.min.replace(tzinfo=ZoneInfo("UTC")), reverse=True)
        c = {"email": e, "domain": e.split("@", 1)[1], "row_count": len(rs)}
        for field in rs[0]:
            c[field] = next((r.get(field, "") for r in rs if r.get(field, "")), "")
        c["email"] = e
        c["email_opt_out"] = any(truthy(r.get("email_opt_out")) for r in rs)
        c["hard_bounced"] = any(truthy(r.get("hard_bounced")) for r in rs)
        owners = {norm_email(r.get("owner_email", "")) for r in rs if r.get("owner_email")}
        c["owner_conflict"] = len(owners) > 1
        c["owner_email"] = norm_email(c.get("owner_email", ""))
        c["open_deal_owner_email"] = norm_email(c.get("open_deal_owner_email", ""))
        if len(rs) > 1:
            notes.append({"type": "merged_duplicate_rows", "email": e, "rows": len(rs)})
        merged[e] = c
    return merged, notes


def possible_duplicates(contacts: dict, personal_domains: set) -> dict:
    """Same first+last name at the same company domain under different emails -> {email: [other emails]}."""
    by_key: dict[tuple, list[str]] = {}
    for e, c in contacts.items():
        dom = (c.get("company_domain") or c["domain"]).lower()
        name = (c.get("first_name", "").strip().lower(), c.get("last_name", "").strip().lower())
        if not all(name):
            continue
        by_key.setdefault((name, dom), []).append(e)
    out: dict[str, set] = {}
    for emails in by_key.values():
        uniq = sorted(set(emails))
        if len(uniq) > 1:
            for e in uniq:
                out.setdefault(e, set()).update(x for x in uniq if x != e)
    return {e: sorted(v) for e, v in out.items()}


def collect_signals(rows: list[dict], contacts: dict, now: datetime, policy: dict) -> tuple[dict, list[dict]]:
    by_email: dict[str, list[dict]] = {}
    unmatched = []
    seen_ids = set()
    for r in rows:
        sid = r.get("signal_id", "")
        if sid and sid in seen_ids:
            continue  # the same signal exported twice
        seen_ids.add(sid)
        e = norm_email(r.get("email", ""))
        try:
            score = float(r.get("score") or 0)
        except ValueError:
            score = 0.0
        occurred = parse_dt(r.get("occurred_at"))
        fresh = bool(occurred and timedelta(0) <= now - occurred <= timedelta(days=policy["signal_max_age_days"]))
        sig = {"signal_id": sid, "type": (r.get("signal_type") or "").strip().lower(), "score": score,
               "occurred_at": occurred, "fresh": fresh, "screen": untrusted.screen(r.get("note", ""))}
        if e not in contacts:
            unmatched.append({"signal_id": sid, "email": e, "type": sig["type"]})
            continue
        by_email.setdefault(e, []).append(sig)
    return by_email, unmatched


def active_memberships(rows: list[dict], active_states: dict) -> tuple[dict, dict]:
    """Return ({email: active memberships}, {email: provider-side flags}).

    A membership in an opted_out or bounced state is a consent/deliverability fact the CRM may not have yet.
    """
    out: dict[str, list[dict]] = {}
    flags: dict[str, set] = {}
    for r in rows:
        prov = (r.get("provider") or "").strip().lower()
        state = (r.get("state") or "").strip().lower()
        e = norm_email(r.get("email", ""))
        if state in active_states.get(prov, []):
            out.setdefault(e, []).append({"provider": prov, "sequence": r.get("sequence_name", ""), "state": state})
        if state in {"opted_out", "unsubscribed"}:
            flags.setdefault(e, set()).add("opted_out")
        if state == "bounced":
            flags.setdefault(e, set()).add("bounced")
    return out, flags


# ---------------------------------------------------------------- time and sender

def resolve_tz(contact: dict, policy: dict) -> tuple[str | None, str]:
    tz = (contact.get("timezone") or "").strip()
    if tz:
        try:
            ZoneInfo(tz)
            return tz, "contact"
        except (ZoneInfoNotFoundError, ValueError):
            pass
    country = (contact.get("country") or "").strip().upper()
    if country in policy["country_single_tz"]:
        return policy["country_single_tz"][country], "country"
    return None, "unknown"


def next_business_slot(now: datetime, tz: str, policy: dict) -> datetime:
    bh = policy["business_hours"]
    local = now.astimezone(ZoneInfo(tz))
    for add in range(0, 8):
        day = (local + timedelta(days=add)).date()
        if day.weekday() not in bh["weekdays"]:
            continue
        start = datetime(day.year, day.month, day.day, bh["start_hour"], tzinfo=ZoneInfo(tz))
        end = datetime(day.year, day.month, day.day, bh["end_hour"], tzinfo=ZoneInfo(tz))
        if local < start:
            return start
        if start <= local < end:
            return local.replace(second=0, microsecond=0)
    return local


def sender_check(contact: dict, owners: dict, play_cfg: dict) -> tuple[str | None, dict]:
    """Return (failing reason or None, sender info). Provider follows the owner's engagement tool."""
    owner = owners.get(contact["owner_email"])
    if not contact["owner_email"] or owner is None:
        return "NO_OWNER", {}
    if owner.get("status", "").lower() != "active":
        return "SENDER_DEPARTED", {"owner": contact["owner_email"]}
    tool = owner.get("engagement_tool", "").strip().lower()
    info = {"owner": contact["owner_email"], "provider": tool}
    if tool == "outreach":
        if not owner.get("outreach_mailbox_id"):
            return "MAILBOX_MISSING", info
        info["mailbox_id"] = owner["outreach_mailbox_id"]
        seq = play_cfg.get("outreach")
        if not seq:
            return "NO_SEQUENCE_FOR_TOOL", info
        info["sequence_id"], info["sequence_name"] = seq["sequence_id"], seq["name"]
        if not contact.get("outreach_prospect_id"):
            return "PROVIDER_RECORD_MISSING", info
        info["person_id"] = contact["outreach_prospect_id"]
    elif tool == "salesloft":
        if not owner.get("salesloft_user_id"):
            return "MAILBOX_MISSING", info
        info["user_id"] = owner["salesloft_user_id"]
        cad = play_cfg.get("salesloft")
        if not cad:
            return "NO_SEQUENCE_FOR_TOOL", info
        info["sequence_id"], info["sequence_name"] = cad["cadence_id"], cad["name"]
        # Salesloft: on behalf of a teammate only for team cadences or the teammate's own cadence.
        if not cad.get("team_cadence") and str(cad.get("owner_user_id")) != str(owner["salesloft_user_id"]):
            return "CADENCE_PERMISSION", info
        if not contact.get("salesloft_person_id"):
            return "PROVIDER_RECORD_MISSING", info
        info["person_id"] = contact["salesloft_person_id"]
    else:
        return "MAILBOX_MISSING", info
    return None, info


def choose_play(signals: list[dict], gong_summary: dict | None, seq_cfg: dict) -> tuple[str, list[str]]:
    reasons = []
    if gong_summary and gong_summary.get("competitor"):
        reasons.append(f"GONG_COMPETITOR:{gong_summary['competitor']}")
        return "competitive_displacement", reasons
    prio = seq_cfg["play_priority"]
    best = sorted(signals, key=lambda s: (-s["score"], prio.index(seq_cfg["signal_to_play"].get(s["type"], "intent_general"))
                                          if seq_cfg["signal_to_play"].get(s["type"], "intent_general") in prio else 99))[0]
    play = seq_cfg["signal_to_play"].get(best["type"], "intent_general")
    reasons.append(f"SIGNAL:{best['type']}:{int(best['score'])}")
    return play, reasons


# ---------------------------------------------------------------- main

def plan(inputs: dict, cfg: dict, now: datetime, llm_client=None, log=None, sleep=None) -> dict:
    policy, seq_cfg = cfg["policy"], cfg["sequences"]
    personal = set(policy["personal_domains"])
    contacts, notes = merge_contacts(inputs.get("contacts", []))
    owners = {norm_email(o["owner_email"]): o for o in inputs.get("owners", [])}
    supp_emails = {norm_email(s.get("value", "")) for s in inputs.get("suppression", []) if s.get("type") == "email"}
    supp_domains = {(s.get("value") or "").strip().lower().lstrip("@") for s in inputs.get("suppression", []) if s.get("type") == "domain"}
    signals, unmatched_signals = collect_signals(inputs.get("signals", []), contacts, now, policy)
    active, prov_flags = active_memberships(inputs.get("memberships", []), policy["active_states"])
    dups = possible_duplicates(contacts, personal)

    # Gong: parse, screen, extract, roll up per contact.
    calls = gong.parse_calls(inputs.get("gong_calls", {}) or {}, inputs.get("gong_transcripts", {}) or {})
    call_map, unmatched_parties = gong.match_calls(calls, contacts)
    extracted = {cid: gong.extract(c, policy["competitors"], llm_client, log=log, sleep=sleep) for cid, c in calls.items()}
    gong_by_contact = {e: gong.summarise_contact(e, cids, calls, extracted, now, policy) for e, cids in call_map.items()}

    decisions, review = [], []
    candidates = sorted(signals)  # only contacts with at least one signal are candidates for enrolment
    eligible = []
    for e in candidates:
        c, sigs, g = contacts[e], signals[e], gong_by_contact.get(e)
        failed: list[str] = []
        detail: dict = {}
        if c["email_opt_out"] or e in supp_emails or c["domain"] in supp_domains:
            failed.append("EXCLUDE:SUPPRESSED"); detail["suppressed_by"] = "crm_or_list"
        if any(s["screen"]["opt_out"] for s in sigs):
            failed.append("EXCLUDE:SUPPRESSED"); detail["suppressed_by"] = "signal_note_opt_out"
        if g and g["opt_out"]:
            failed.append("EXCLUDE:SUPPRESSED"); detail["suppressed_by"] = "gong_call_opt_out"
        if "opted_out" in prov_flags.get(e, ()):
            failed.append("EXCLUDE:SUPPRESSED"); detail["suppressed_by"] = "engagement_tool_opted_out"
        if c["hard_bounced"] or "bounced" in prov_flags.get(e, ()):
            failed.append("EXCLUDE:BOUNCED")
        if (c.get("account_type", "").lower() in policy["customer_account_types"]
                or c.get("lifecycle_stage", "").lower() in policy["customer_lifecycle_stages"]):
            failed.append("EXCLUDE:CUSTOMER")
        if e in dups:
            failed.append("REVIEW:POSSIBLE_DUPLICATE"); detail["possible_duplicates"] = len(dups[e])
        if c["owner_conflict"]:
            failed.append("REVIEW:OWNER_CONFLICT")
        if any(s["screen"]["status"] == "quarantined" for s in sigs):
            failed.append("REVIEW:QUARANTINED_TEXT")
        if e in active:
            failed.append("EXCLUDE:ACTIVE_IN_SEQUENCE"); detail["active_in"] = [f"{a['provider']}:{a['state']}" for a in active[e]]
        if c.get("open_deal_id"):
            failed.append("HOLD:OPEN_DEAL")
        if g and g["recent_call"]:
            failed.append("HOLD:RECENT_CONVERSATION")
        if g and g["defer_until"]:
            failed.append("EXCLUDE:DEFER_REQUESTED"); detail["defer_until"] = iso(g["defer_until"])
        last_fin = parse_dt(c.get("last_sequence_finished_at"))
        if last_fin and now - last_fin < timedelta(days=policy["cooldown_days"]):
            failed.append("EXCLUDE:COOLDOWN")
        fresh = [s for s in sigs if s["fresh"] and s["score"] >= policy["signal_min_score"]]
        if not fresh:
            failed.append("NO_ACTION:LOW_SIGNAL")
        if c["domain"] in personal:
            failed.append("REVIEW:PERSONAL_EMAIL")
        play, play_reasons = (choose_play(fresh, g, seq_cfg) if fresh else (None, []))
        sender = {}
        if play:
            why, sender = sender_check(c, owners, seq_cfg["plays"][play])
            if why:
                failed.append(f"REVIEW:{why}")
        tz, tz_src = resolve_tz(c, policy)
        if tz is None:
            failed.append("REVIEW:TIMEZONE_UNKNOWN")
        rec = {"email": e, "contact_id": c.get("contact_id", ""), "company": c.get("company", ""),
               "account_key": (c.get("company_domain") or c["domain"]).lower(), "owner_email": c["owner_email"],
               "gates_failed": failed, "detail": detail, "play": play, "play_reasons": play_reasons,
               "sender": sender, "tz": tz, "tz_source": tz_src,
               "score": max([s["score"] for s in fresh], default=0), "signal_types": sorted({s["type"] for s in sigs}),
               "gong_calls": g["calls"] if g else [], "gong_quarantined": g["quarantined"] if g else 0}
        if failed:
            rec["decision"] = failed[0]
        else:
            rec["decision"] = None
            eligible.append(rec)
        decisions.append(rec)

    # Capacity: highest score first, then email for a stable order.
    per_sender: dict[str, int] = {}
    per_account: dict[str, int] = {}
    for rec in sorted(eligible, key=lambda r: (-r["score"], r["email"])):
        if per_account.get(rec["account_key"], 0) >= policy["max_per_account_per_run"]:
            rec["decision"] = "WAITLIST:ACCOUNT_CAP"; rec["gates_failed"].append(rec["decision"]); continue
        if per_sender.get(rec["owner_email"], 0) >= policy["max_new_per_sender_per_run"]:
            rec["decision"] = "WAITLIST:SENDER_CAP"; rec["gates_failed"].append(rec["decision"]); continue
        per_account[rec["account_key"]] = per_account.get(rec["account_key"], 0) + 1
        per_sender[rec["owner_email"]] = per_sender.get(rec["owner_email"], 0) + 1
        rec["decision"] = f"ENROL:{rec['play']}"
        rec["first_touch_not_before"] = iso(next_business_slot(now, rec["tz"], policy))

    for rec in decisions:
        if rec["decision"].split(":")[0] in {"REVIEW", "HOLD"}:
            review.append({"email": rec["email"], "contact_id": rec["contact_id"], "decision": rec["decision"],
                           "owner_email": rec["owner_email"], "all_gates": "|".join(rec["gates_failed"]),
                           "what_to_check": REVIEW_HINTS.get(rec["decision"].split(":", 1)[1], "Check the record")})
    for u in unmatched_signals:
        review.append({"email": u["email"], "contact_id": "", "decision": "REVIEW:UNMATCHED_SIGNAL", "owner_email": "",
                       "all_gates": "", "what_to_check": REVIEW_HINTS["UNMATCHED_SIGNAL"]})
    for cid, call in calls.items():
        if call["quarantined"]:
            review.append({"email": "", "contact_id": "", "decision": "REVIEW:TRANSCRIPT_QUARANTINE", "owner_email": "",
                           "all_gates": f"call {cid}: {call['quarantined']} sentence(s)",
                           "what_to_check": REVIEW_HINTS["TRANSCRIPT_QUARANTINE"]})

    proposals = crm_proposals(contacts, call_map, calls, extracted, gong_by_contact, now, policy)
    return {"decisions": decisions, "review": review, "proposals": proposals, "notes": notes,
            "unmatched_participants": unmatched_parties, "calls": calls, "extracted": extracted,
            "gong_by_contact": gong_by_contact}


REVIEW_HINTS = {
    "POSSIBLE_DUPLICATE": "Same name at the same company under another email. Merge or confirm in the CRM first.",
    "OWNER_CONFLICT": "Duplicate CRM rows disagree on owner. Fix ownership, then re-export.",
    "QUARANTINED_TEXT": "Signal note reads like instructions. Read it in the source tool; it was not used.",
    "OPEN_DEAL": "Open deal. Ask the deal owner before any sequence; the owner may prefer a manual touch.",
    "RECENT_CONVERSATION": "Recent Gong call. See the proposed CRM task instead of a sequence.",
    "PERSONAL_EMAIL": "Personal address. Confirm lawful basis and a work address before prospecting.",
    "NO_OWNER": "No active owner in owners.csv. Assign one in the CRM.",
    "SENDER_DEPARTED": "Owner has left. Reassign the contact before enrolment.",
    "MAILBOX_MISSING": "Owner has no connected mailbox/user in the engagement tool.",
    "NO_SEQUENCE_FOR_TOOL": "No sequence/cadence configured for this play in the owner's tool.",
    "CADENCE_PERMISSION": "Personal cadence owned by someone else. Use a team cadence or the owner's own.",
    "PROVIDER_RECORD_MISSING": "No prospect/person id in the engagement tool. Sync the record first.",
    "TIMEZONE_UNKNOWN": "No valid timezone and the country spans several. Set the timezone field.",
    "UNMATCHED_SIGNAL": "Signal for an email not in the CRM export. Create or match the contact first.",
    "TRANSCRIPT_QUARANTINE": "Transcript sentence(s) read like instructions. Listen in Gong; text was not used.",
}


def crm_proposals(contacts, call_map, calls, extracted, gong_by_contact, now, policy) -> list[dict]:
    """CRM note/task/property proposals from Gong facts. Proposals only; nothing is written."""
    out = []
    for e in sorted(call_map):
        c, g = contacts[e], gong_by_contact[e]
        for cid in g["calls"]:
            call, facts = calls[cid], extracted[cid]["facts"]
            started = call["started"]
            if facts:
                parts = []
                for f in facts:
                    parts.append(f"{f['type']}: {f['value']} (quote: \"{untrusted.redact(f['quote'])[:200]}\")")
                out.append({"proposal_type": "note", "record_type": "contact", "record_id": c.get("contact_id", ""),
                            "email": e, "owner_email": c["owner_email"], "call_id": cid, "due_date": "",
                            "body": f"Gong call {iso(started)[:10]} ({len(facts)} fact(s), source {extracted[cid]['mode']}): " + " | ".join(parts)})
            for f in facts:
                if f["type"] == "next_step" and started and now - started <= timedelta(days=policy["recent_call_days"]):
                    out.append({"proposal_type": "task", "record_type": "contact", "record_id": c.get("contact_id", ""),
                                "email": e, "owner_email": c["owner_email"], "call_id": cid,
                                "due_date": iso(started + timedelta(days=2))[:10],
                                "body": f"Follow up on agreed next step: \"{untrusted.redact(f['quote'])[:200]}\""})
                if f["type"] == "defer_request" and started:
                    out.append({"proposal_type": "task", "record_type": "contact", "record_id": c.get("contact_id", ""),
                                "email": e, "owner_email": c["owner_email"], "call_id": cid,
                                "due_date": iso(started + timedelta(days=policy["defer_days"]))[:10],
                                "body": f"Re-engage: prospect asked to reconnect later (\"{untrusted.redact(f['quote'])[:200]}\")"})
        if g["opt_out"]:
            out.append({"proposal_type": "property_change", "record_type": "contact", "record_id": c.get("contact_id", ""),
                        "email": e, "owner_email": c["owner_email"], "call_id": "|".join(g["calls"]), "due_date": "",
                        "body": "Set email opt-out to true: prospect asked not to be contacted on a recorded call. Confirm in Gong first."})
    return out
