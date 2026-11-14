"""In-process fakes of the Outreach, Salesloft and Gong APIs. No network, no real accounts.

Verified against public docs (see docs/SOURCES.md):
  Outreach  POST /api/v2/sequenceStates, JSON:API body with prospect/sequence/mailbox relationships,
            Content-Type application/vnd.api+json (415 otherwise), 429 with X-RateLimit-* and Retry-After,
            error id "rateLimitExceeded", state values pending/active/paused/finished/...
  Salesloft POST /v2/cadence_memberships with person_id, cadence_id, user_id as query parameters;
            response fields currently_on_cadence and current_state; team-level 600 cost per minute with
            x-ratelimit-endpoint-cost and x-ratelimit-remaining-minute headers.
  Gong      POST /v2/calls/extensive and /v2/calls/transcript, records.cursor pagination, 3 calls per
            second, 429 with Retry-After.
Modelled, not verified: list/filter parameters used for reconciliation, the Salesloft 429 response,
the {"data": ...} envelope, and error codes for permission failures. The fakes also create a duplicate
if asked twice (the worst case), so client-side idempotency is what prevents double enrolment.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field


class VirtualClock:
    """Shared fake time. sleep() advances it, so Retry-After waits cost nothing in tests."""

    def __init__(self, start: float = 1_800_000_000.0):
        self.t = start
        self.slept = 0.0

    def time(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(0.0, seconds)
        self.slept += max(0.0, seconds)


class ConnectionLost(Exception):
    """The request may or may not have been applied. Callers must reconcile before retrying."""


@dataclass
class Response:
    status: int
    json: dict
    headers: dict = field(default_factory=dict)


class FaultPlan:
    """Deterministic fault injection keyed by the n-th write call (1-based) or n-th call overall."""

    def __init__(self, write_faults: dict | None = None, call_faults: dict | None = None):
        self.write_faults = dict(write_faults or {})  # n -> "lost_after_commit" | "503" | "422"
        self.call_faults = dict(call_faults or {})    # n -> ("429", retry_after) | "503"
        self.writes = 0
        self.calls = 0


class _Base:
    def __init__(self, clock: VirtualClock, faults: FaultPlan | None = None):
        self.clock = clock
        self.faults = faults or FaultPlan()
        self.log: list[dict] = []

    def _call_fault(self):
        self.faults.calls += 1
        f = self.faults.call_faults.pop(self.faults.calls, None)
        if f is None:
            return None
        if isinstance(f, tuple) and f[0] == "429":
            return self._rate_limited(f[1])
        if f == "503":
            return Response(503, {"errors": [{"title": "Service Unavailable"}]})
        return None


class MockOutreach(_Base):
    """sequenceStates on a per-user hourly budget (10,000 by default, lower it to exercise 429s)."""

    def __init__(self, clock, prospects, sequences, mailboxes, existing_states=(), hourly_limit=10_000, faults=None):
        super().__init__(clock, faults)
        self.prospects, self.sequences, self.mailboxes = set(map(str, prospects)), set(map(str, sequences)), set(map(str, mailboxes))
        self.states: list[dict] = []
        self._ids = itertools.count(1001)
        self.hourly_limit = hourly_limit
        self.window_start, self.used = clock.time(), 0
        for pid, sid, state in existing_states:
            self._create(str(pid), str(sid), "1", state)

    def _rate_limited(self, retry_after):
        reset = int(retry_after)
        return Response(429, {"errors": [{"id": "rateLimitExceeded", "title": "Rate Limit Exceeded",
                                          "detail": f"You have exceeded your permitted rate limit of {self.hourly_limit}"}]},
                        {"X-RateLimit-Limit": str(self.hourly_limit), "X-RateLimit-Remaining": "0",
                         "X-RateLimit-Reset": str(reset), "Retry-After": str(reset)})

    def _budget(self):
        if self.clock.time() - self.window_start >= 3600:
            self.window_start, self.used = self.clock.time(), 0
        if self.used >= self.hourly_limit:
            return self._rate_limited(max(1, int(3600 - (self.clock.time() - self.window_start))))
        self.used += 1
        return None

    def _headers(self):
        return {"X-RateLimit-Limit": str(self.hourly_limit), "X-RateLimit-Remaining": str(self.hourly_limit - self.used)}

    def _create(self, pid, sid, mid, state="active"):
        rec = {"type": "sequenceState", "id": next(self._ids),
               "attributes": {"state": state, "createdAt": "", "stateChangedAt": "", "updatedAt": ""},
               "relationships": {"prospect": {"data": {"type": "prospect", "id": int(pid)}},
                                 "sequence": {"data": {"type": "sequence", "id": int(sid)}},
                                 "mailbox": {"data": {"type": "mailbox", "id": int(mid)}}}}
        self.states.append(rec)
        return rec

    def request(self, method, path, params=None, json=None, headers=None):
        self.log.append({"method": method, "path": path, "params": params})
        r = self._call_fault() or self._budget()
        if r:
            return r
        if method == "POST" and path == "/api/v2/sequenceStates":
            if (headers or {}).get("Content-Type") != "application/vnd.api+json":
                return Response(415, {"errors": [{"id": "unsupportedMediaType", "title": "Unsupported Media Type"}]})
            rel = (json or {}).get("data", {}).get("relationships", {})
            try:
                pid, sid, mid = (str(rel[k]["data"]["id"]) for k in ("prospect", "sequence", "mailbox"))
            except (KeyError, TypeError):
                return Response(422, {"errors": [{"title": "Validation Error", "detail": "relationships missing"}]})
            if pid not in self.prospects or sid not in self.sequences or mid not in self.mailboxes:
                return Response(422, {"errors": [{"title": "Validation Error", "detail": "unknown prospect/sequence/mailbox"}]})
            self.faults.writes += 1
            wf = self.faults.write_faults.pop(self.faults.writes, None)
            if wf == "503":
                return Response(503, {"errors": [{"title": "Service Unavailable"}]})
            if wf == "422":
                return Response(422, {"errors": [{"title": "Validation Error", "detail": "prospect is opted out"}]})
            rec = self._create(pid, sid, mid)
            if wf == "lost_after_commit":
                raise ConnectionLost("response lost after the server committed the write")
            return Response(201, {"data": rec}, self._headers())
        if method == "GET" and path == "/api/v2/sequenceStates":
            p = params or {}
            rows = [s for s in self.states
                    if (not p.get("filter[prospect][id]") or str(s["relationships"]["prospect"]["data"]["id"]) == str(p["filter[prospect][id]"]))
                    and (not p.get("filter[sequence][id]") or str(s["relationships"]["sequence"]["data"]["id"]) == str(p["filter[sequence][id]"]))]
            limit, offset = int(p.get("page[limit]", 50)), int(p.get("page[offset]", 0))
            page = rows[offset: offset + limit]
            links = {}
            if offset + limit < len(rows):
                links["next"] = f"/api/v2/sequenceStates?page[limit]={limit}&page[offset]={offset + limit}"
            return Response(200, {"data": page, "links": links}, self._headers())
        return Response(404, {"errors": [{"title": "Not Found"}]})

    def active_count(self, pid, sid=None, active=("pending", "active", "paused")):
        return sum(1 for s in self.states if str(s["relationships"]["prospect"]["data"]["id"]) == str(pid)
                   and (sid is None or str(s["relationships"]["sequence"]["data"]["id"]) == str(sid))
                   and s["attributes"]["state"] in active)


class MockSalesloft(_Base):
    """cadence_memberships on a team-level cost budget per minute (600 by default)."""

    def __init__(self, clock, people, cadences, users, existing=(), minute_budget=600, faults=None):
        super().__init__(clock, faults)
        self.people, self.users = set(map(str, people)), set(map(str, users))
        self.cadences = {str(k): v for k, v in cadences.items()}  # id -> {"team_cadence": bool, "owner_user_id": ..}
        self.memberships: list[dict] = []
        self._ids = itertools.count(5001)
        self.minute_budget = minute_budget
        self.window_start, self.used = clock.time(), 0
        for pid, cid, state in existing:
            self._create(str(pid), str(cid), state)

    def _rate_limited(self, retry_after):
        return Response(429, {"error": "rate limited"}, {"Retry-After": str(int(retry_after)), "x-ratelimit-remaining-minute": "0"})

    def _budget(self, cost=1):
        if self.clock.time() - self.window_start >= 60:
            self.window_start, self.used = self.clock.time(), 0
        if self.used + cost > self.minute_budget:
            return self._rate_limited(max(1, int(60 - (self.clock.time() - self.window_start))))
        self.used += cost
        return None

    def _headers(self, cost=1):
        return {"x-ratelimit-endpoint-cost": str(cost), "x-ratelimit-remaining-minute": str(self.minute_budget - self.used)}

    def _create(self, pid, cid, state="staged"):
        rec = {"id": next(self._ids), "added_at": "", "created_at": "", "updated_at": "", "person_deleted": False,
               "currently_on_cadence": state not in {"completed", "removed", "removed_no_action", "archived"},
               "current_state": state, "cadence": {"id": int(cid)}, "person": {"id": int(pid)}}
        self.memberships.append(rec)
        return rec

    def request(self, method, path, params=None, json=None, headers=None):
        self.log.append({"method": method, "path": path, "params": params})
        r = self._call_fault() or self._budget()
        if r:
            return r
        p = {k: str(v) for k, v in (params or {}).items()}
        if method == "POST" and path == "/v2/cadence_memberships":
            pid, cid, uid = p.get("person_id"), p.get("cadence_id"), p.get("user_id")
            if not pid or not cid or pid not in self.people or cid not in self.cadences:
                return Response(422, {"errors": {"person_id": ["must be visible"]}})
            cad = self.cadences[cid]
            if uid and not cad.get("team_cadence") and str(cad.get("owner_user_id")) != uid:
                return Response(403, {"error": "cannot add on behalf of a teammate to a personal cadence"})
            self.faults.writes += 1
            wf = self.faults.write_faults.pop(self.faults.writes, None)
            if wf == "503":
                return Response(503, {"error": "unavailable"})
            if wf == "422":
                return Response(422, {"errors": {"person_id": ["do not contact"]}})
            rec = self._create(pid, cid)
            if wf == "lost_after_commit":
                raise ConnectionLost("response lost after the server committed the write")
            return Response(200, {"data": rec}, self._headers())
        if method == "GET" and path == "/v2/cadence_memberships":
            rows = [m for m in self.memberships if (not p.get("person_id") or str(m["person"]["id"]) == p["person_id"])
                    and (not p.get("cadence_id") or str(m["cadence"]["id"]) == p["cadence_id"])]
            per, page = int(p.get("per_page", 25)), int(p.get("page", 1))
            chunk = rows[(page - 1) * per: page * per]
            nxt = page + 1 if page * per < len(rows) else None
            return Response(200, {"data": chunk, "metadata": {"paging": {"per_page": per, "current_page": page, "next_page": nxt}}}, self._headers())
        return Response(404, {"error": "not found"})

    def active_count(self, pid, cid=None):
        return sum(1 for m in self.memberships if str(m["person"]["id"]) == str(pid)
                   and (cid is None or str(m["cadence"]["id"]) == str(cid)) and m["currently_on_cadence"])


class MockGong(_Base):
    """Serves an extensive-calls doc and a transcript doc page by page with records.cursor; 3 calls/second."""

    def __init__(self, clock, calls_doc, transcripts_doc, page_size=2, per_second=3, faults=None):
        super().__init__(clock, faults)
        self.calls = calls_doc.get("calls", [])
        self.transcripts = transcripts_doc.get("callTranscripts", [])
        self.page_size, self.per_second = page_size, per_second
        self.second, self.in_second = int(clock.time()), 0

    def _rate_limited(self, retry_after):
        return Response(429, {"errors": ["Too many requests"]}, {"Retry-After": str(int(retry_after))})

    def _budget(self):
        now = int(self.clock.time())
        if now != self.second:
            self.second, self.in_second = now, 0
        if self.in_second >= self.per_second:
            return self._rate_limited(1)
        self.in_second += 1
        return None

    def request(self, method, path, params=None, json=None, headers=None):
        self.log.append({"method": method, "path": path, "cursor": (json or {}).get("cursor")})
        r = self._call_fault() or self._budget()
        if r:
            return r
        key = {"/v2/calls/extensive": ("calls", self.calls), "/v2/calls/transcript": ("callTranscripts", self.transcripts)}.get(path)
        if method != "POST" or key is None:
            return Response(404, {"errors": ["not found"]})
        name, rows = key
        start = int((json or {}).get("cursor") or 0)
        chunk = rows[start: start + self.page_size]
        records = {"totalRecords": len(rows), "currentPageSize": len(chunk), "currentPageNumber": start // self.page_size}
        if start + self.page_size < len(rows):
            records["cursor"] = str(start + self.page_size)
        return Response(200, {"requestId": f"req-{len(self.log)}", "records": records, name: chunk})
