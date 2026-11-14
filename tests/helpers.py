from __future__ import annotations

from datetime import datetime, timezone

from enrol_agent.pipeline import load_config
from enrol_agent.util import read_csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 11, 14, 10, 0, tzinfo=timezone.utc)
CFG = load_config()


def contact(email, owner="alex.morgan@acmeco.example", **kw):
    row = {"contact_id": "T-1", "email": email, "first_name": "Test", "last_name": "Person", "company": "Co",
           "company_domain": email.split("@")[-1], "owner_email": owner, "lifecycle_stage": "lead", "account_type": "Prospect",
           "open_deal_id": "", "email_opt_out": "", "hard_bounced": "", "timezone": "Europe/London", "country": "GB",
           "last_sequence_finished_at": "", "outreach_prospect_id": "2001", "salesloft_person_id": "", "updated_at": "2026-11-10"}
    row.update(kw)
    return row


def signal(email, stype="pricing_page", score="80", at="2026-11-12T10:00:00Z", note="", sid="X1"):
    return {"signal_id": sid, "email": email, "signal_type": stype, "score": score, "occurred_at": at, "note": note}


def inputs(contacts, signals, **kw):
    d = {"contacts": contacts, "signals": signals, "memberships": [], "suppression": [],
         "owners": read_csv(ROOT / "sample_owners.csv"), "gong_calls": {}, "gong_transcripts": {}}
    d.update(kw)
    return d
