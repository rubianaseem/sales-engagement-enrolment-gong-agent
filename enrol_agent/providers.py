"""Provider adapters: one enrolment plan item -> the request each engagement tool expects.

The plan is provider-neutral. Adapters own the wire format, the reconcile lookup used after a lost
response, and how to read "is this person already on a sequence/cadence".

Outreach create (verified shape): POST /api/v2/sequenceStates, JSON:API body with prospect, sequence
and mailbox relationships, Content-Type application/vnd.api+json.
Salesloft create (verified shape): POST /v2/cadence_memberships with person_id, cadence_id and user_id
as query parameters.
Lookups (modelled on the docs' filtering/paging patterns, not verified against a live account):
Outreach GET /api/v2/sequenceStates?filter[prospect][id]=..; Salesloft GET /v2/cadence_memberships?person_id=..
"""
from __future__ import annotations

OUTREACH_ACTIVE = {"pending", "active", "paused"}


class ProviderAdapter:
    name = "base"

    def enrol_request(self, item: dict) -> dict:
        raise NotImplementedError

    def lookup_request(self, item: dict, any_sequence: bool = False, page: int = 0) -> dict:
        raise NotImplementedError

    def parse_lookup(self, body: dict, item: dict) -> tuple[list[dict], object]:
        """Return (active memberships as {"id", "sequence_id", "state"}, next page token or None)."""
        raise NotImplementedError

    def parse_create(self, body: dict) -> str:
        raise NotImplementedError


class OutreachAdapter(ProviderAdapter):
    name = "outreach"
    PAGE = 50

    def enrol_request(self, item):
        return {"method": "POST", "path": "/api/v2/sequenceStates",
                "headers": {"Content-Type": "application/vnd.api+json"},
                "json": {"data": {"type": "sequenceState", "relationships": {
                    "prospect": {"data": {"type": "prospect", "id": int(item["person_id"])}},
                    "sequence": {"data": {"type": "sequence", "id": int(item["sequence_id"])}},
                    "mailbox": {"data": {"type": "mailbox", "id": int(item["mailbox_id"])}}}}}}

    def lookup_request(self, item, any_sequence=False, page=0):
        params = {"filter[prospect][id]": str(item["person_id"]), "page[limit]": str(self.PAGE), "page[offset]": str(page * self.PAGE)}
        if not any_sequence:
            params["filter[sequence][id]"] = str(item["sequence_id"])
        return {"method": "GET", "path": "/api/v2/sequenceStates", "params": params}

    def parse_lookup(self, body, item):
        rows = [{"id": str(s["id"]), "sequence_id": str(s["relationships"]["sequence"]["data"]["id"]),
                 "state": s["attributes"]["state"]} for s in body.get("data", []) if s["attributes"]["state"] in OUTREACH_ACTIVE]
        return rows, ("next" if body.get("links", {}).get("next") else None)

    def parse_create(self, body):
        return str(body["data"]["id"])


class SalesloftAdapter(ProviderAdapter):
    name = "salesloft"
    PAGE = 25

    def enrol_request(self, item):
        return {"method": "POST", "path": "/v2/cadence_memberships",
                "params": {"person_id": str(item["person_id"]), "cadence_id": str(item["sequence_id"]), "user_id": str(item["user_id"])}}

    def lookup_request(self, item, any_sequence=False, page=0):
        params = {"person_id": str(item["person_id"]), "per_page": str(self.PAGE), "page": str(page + 1)}
        if not any_sequence:
            params["cadence_id"] = str(item["sequence_id"])
        return {"method": "GET", "path": "/v2/cadence_memberships", "params": params}

    def parse_lookup(self, body, item):
        rows = [{"id": str(m["id"]), "sequence_id": str(m["cadence"]["id"]), "state": m["current_state"]}
                for m in body.get("data", []) if m.get("currently_on_cadence")]
        return rows, body.get("metadata", {}).get("paging", {}).get("next_page")

    def parse_create(self, body):
        return str(body["data"]["id"])


ADAPTERS = {"outreach": OutreachAdapter(), "salesloft": SalesloftAdapter()}
