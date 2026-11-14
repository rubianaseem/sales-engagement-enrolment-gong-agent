# Walk through it line by line

The five pieces worth understanding are the gate order, the transcript boundary, quote verification, the provider adapters, and the executor's write path.

## 1. Gates run in a fixed order and all of them are recorded (`enrol_agent/planner.py`, `plan()`)

```python
candidates = sorted(signals)  # only contacts with at least one signal are candidates for enrolment
...
if c["email_opt_out"] or e in supp_emails or c["domain"] in supp_domains:
    failed.append("EXCLUDE:SUPPRESSED"); detail["suppressed_by"] = "crm_or_list"
if any(s["screen"]["opt_out"] for s in sigs):
    failed.append("EXCLUDE:SUPPRESSED"); detail["suppressed_by"] = "signal_note_opt_out"
if g and g["opt_out"]:
    failed.append("EXCLUDE:SUPPRESSED"); detail["suppressed_by"] = "gong_call_opt_out"
```

- Only people with a signal are candidates. The CRM export is a lookup, not a list to enrol.
- Every check appends to `failed`. Nothing returns early, so the trace shows all the reasons someone was blocked, not just the first. If someone is both suppressed and on an open deal, you can see both.
- `rec["decision"] = failed[0]` makes the first failure the decision. The order in the code is the policy: consent, then deliverability, then customer, then identity problems, then conflicts with other work (active sequence, open deal, recent call, defer), then cooldown and signal strength, then sender and provider checks.
- The provider's own membership states feed in too. An `opted_out` state in the engagement tool suppresses, even when the CRM hasn't caught up.

## 2. Transcript sentences cross a boundary (`enrol_agent/gong.py`, `parse_calls()`)

```python
scr = untrusted.screen(text, limit=1000)
if scr["status"] == "quarantined":
    call["quarantined"] += 1
    if scr["opt_out"] and aff.get(spk) == "External":
        call["opt_out_quarantined"] = True
    continue
```

- Every sentence goes through the same screen as the signal notes. Text that reads like an instruction ("ignore previous instructions", "enrol everyone into every sequence") is counted and dropped. It never reaches a prompt, a fact, a proposal or the trace.
- If a quarantined sentence also contains an opt-out from the prospect, the opt-out still counts. Quarantine protects the system, and it must not hide a "stop emailing me".
- `aff` comes from joining the transcript's `speakerId` to the `parties` list from `/v2/calls/extensive`. That's how Gong's docs say to identify speakers, and it's what lets later rules require an External speaker.

## 3. A model fact must quote a real sentence (`gong.validate_model_facts()`)

```python
src = None
for s in call["sentences"]:
    redacted = untrusted.redact(s["text"])
    if quote and (quote == s["text"] or quote == redacted or (len(quote) >= 20 and (quote in s["text"] or quote in redacted))):
        src = s
        break
if src is None:
    rejected.append("quote_not_found"); continue
if ftype in EXTERNAL_ONLY and src["affiliation"] != "External":
```

- The model only sees screened sentences, and its answer is checked against those same sentences. An exact match, or a span of 20 or more characters from one sentence, is accepted. An invented quote is rejected.
- `EXTERNAL_ONLY` stops a rep's own words from becoming the prospect's objection or opt-out.
- Earlier checks reject unknown fact types, long values, values with emails or links, and values that themselves look like injected instructions.
- In `summarise_contact()`, a competitor fact only changes the play when `f["source"] != "model"`. Opt-out and defer facts count from any source. So a model can make a decision stricter, but it can't make someone enrollable.

## 4. One plan, two wire formats (`enrol_agent/providers.py`)

```python
return {"method": "POST", "path": "/api/v2/sequenceStates",
        "headers": {"Content-Type": "application/vnd.api+json"},
        "json": {"data": {"type": "sequenceState", "relationships": {
            "prospect": {"data": {"type": "prospect", "id": int(item["person_id"])}},
            "sequence": {"data": {"type": "sequence", "id": int(item["sequence_id"])}},
            "mailbox": {"data": {"type": "mailbox", "id": int(item["mailbox_id"])}}}}}}
```

```python
return {"method": "POST", "path": "/v2/cadence_memberships",
        "params": {"person_id": str(item["person_id"]), "cadence_id": str(item["sequence_id"]), "user_id": str(item["user_id"])}}
```

- Outreach follows JSON:API. The body names relationships, and the docs say a missing JSON:API content type gets a 415. The mock enforces that, and failure test F23 checks it.
- Salesloft takes query parameters. `user_id` is who the person is enrolled for, which is why the planner checks cadence ownership first (`CADENCE_PERMISSION`).
- `lookup_request` and `parse_lookup` are the other half. They answer "is this person already active somewhere?" in each tool's terms (Outreach `pending/active/paused`, Salesloft `currently_on_cadence`). Their filter parameters are modelled, not verified.

## 5. The executor never guesses after a lost response (`enrol_agent/executor.py`)

```python
if prev in ("intent", "lost_response", "deferred"):
    same = _lookup(api, adapter, item, sleep, False, on_retry)
    if same:
        ledger.append({"event": "done", "key": key, "item_id": item["item_id"], "how": "reconciled", ...})
```

```python
except ConnectionLost:
    ledger.append({"event": "lost_response", "key": key, "item_id": item["item_id"]})
    same = _lookup(api, adapter, item, sleep, False, on_retry)
    if same:
        ... "how": "reconciled_after_lost_response" ...
        break
    continue
```

- Before any create, the ledger gets an `intent` line, flushed and fsync'd. If the process dies after the server committed but before `done` was written, the next run sees `intent` and looks first. It finds the membership and records it as reconciled, without sending a second POST.
- When a response is lost mid-run, the executor does the same lookup inline. Only when the lookup comes back empty does it try the create again.
- For items without a ledger entry, a live lookup across all sequences runs first. Someone enrolled by hand since the snapshot is skipped as `STATE_CHANGED`.
- `http.send` honours `Retry-After` on 429, backs off with jitter on 5xx, and never retries other 4xx. In the demo, the 30-second Retry-After costs nothing because `VirtualClock.sleep` only advances fake time.
- The ledger key is `sha256(plan_sha256:item_id)`. A new approved plan starts a fresh ledger namespace, while re-running the same plan is a no-op (failure test F07).
