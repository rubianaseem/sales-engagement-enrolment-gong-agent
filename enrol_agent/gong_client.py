"""Pull calls and transcripts from the (mock) Gong API with cursor pagination and 429 handling.

Gong's docs: repeat the call with records.cursor and keep every other input the same; 429 comes with
Retry-After. This client is exercised only against MockGong.
"""
from __future__ import annotations

from .http import send


def fetch_all(api, path: str, list_key: str, flt: dict, sleep, content_selector: dict | None = None, on_retry=None) -> dict:
    out, cursor, pages = [], None, 0
    while True:
        body = {"filter": flt}
        if content_selector:
            body["contentSelector"] = content_selector
        if cursor:
            body["cursor"] = cursor
        resp = send(api, {"method": "POST", "path": path, "json": body}, sleep, on_retry=on_retry)
        if resp.status != 200:
            raise RuntimeError(f"Gong {path} returned {resp.status}")
        pages += 1
        out.extend(resp.json.get(list_key, []))
        cursor = resp.json.get("records", {}).get("cursor")
        if not cursor:
            break
    return {list_key: out, "pages": pages}


def pull(api, from_dt: str, to_dt: str, sleep, on_retry=None) -> tuple[dict, dict]:
    flt = {"fromDateTime": from_dt, "toDateTime": to_dt}
    selector = {"exposedFields": {"parties": True, "content": {"trackers": True}}}
    calls = fetch_all(api, "/v2/calls/extensive", "calls", flt, sleep, selector, on_retry)
    transcripts = fetch_all(api, "/v2/calls/transcript", "callTranscripts", flt, sleep, None, on_retry)
    return calls, transcripts
