# Architecture

```mermaid
flowchart TD
  A[CRM contacts CSV] --> N[normalise + merge: most restrictive flags, owner conflicts, possible duplicates]
  B[signals CSV] --> N
  C[memberships CSV: current sequences/cadences] --> N
  G[(Mock Gong API)] -->|/v2/calls/extensive + /v2/calls/transcript, cursor, 429| P[parse + screen sentences]
  P --> Q[quarantine injected sentences]
  P --> X[facts: rules, optional Claude behind quote validator]
  X --> R[roll up per contact: recent call, opt-out, defer, competitor]
  N --> E[ordered eligibility gates with reason codes]
  R --> E
  E --> S[play selection + sender check: owner tool, mailbox/user, cadence permission, provider record, timezone]
  S --> K[capacity: account cap, sender cap]
  K --> PL[enrolment_plan.json: provider-neutral items + adapter requests]
  E --> RQ[review_queue.csv]
  X --> CP[crm_proposals.csv: notes, tasks, opt-out property change]
  PL -->|named approver + SHA-256 + TTL| AP[approvals.jsonl, released/]
  AP --> EX[executor: ledger, live re-check, retries, reconcile]
  EX -->|Outreach adapter| MO[(Mock Outreach)]
  EX -->|Salesloft adapter| MS[(Mock Salesloft)]
  E --> T[decision_trace.jsonl: hash chain, pseudonyms]
  EX --> L[execution_ledger.jsonl]
```

Nothing to the right of the approval gate talks to a real system. In production, the arrow into Outreach or Salesloft is a person working from the released plan, or a reviewed client behind the same gate.

## Stages and data contracts

| Stage | Module | Input | Output | Deterministic? |
|---|---|---|---|---|
| Load | `pipeline.load_inputs` | sample CSV/JSON exports | dicts plus input SHA-256 | Yes |
| Gong pull | `gong_client.pull` | mock Gong API | extensive and transcript docs (all pages) | Yes |
| Parse and screen | `gong.parse_calls` | Gong docs | calls with parties, trackers, clean sentences, quarantine counts | Yes |
| Extract | `gong.extract` | one call | facts with quote, speaker, source (rules, tracker or model) | Rules yes; model optional and validated |
| Merge | `planner.merge_contacts` | contact rows | one record per email, most restrictive flags | Yes |
| Gates | `planner.plan` | merged inputs | decision code plus every failed gate | Yes |
| Capacity | `planner.plan` | eligible records | ENROL or WAITLIST | Yes (score, then email) |
| Plan | `pipeline.run_plan` | decisions | `enrolment_plan.json`, CSVs, brief, manifest | Yes |
| Approve and release | `approval` | file, SHA-256, approver | approvals.jsonl, released copy | Yes |
| Execute | `executor.execute` | released plan, mock APIs | ledger, report | Yes (faults are injected) |

### `enrolment_plan.v1` item

```json
{"item_id": "outreach:2001:301", "provider": "outreach", "person_id": "2001", "sequence_id": "301",
 "sequence_name": "OB - Pricing intent (3 steps)", "mailbox_id": "11", "subject": "e_306d61e61457ef09",
 "contact_id": "C-1001", "play": "high_intent_pricing", "reasons": ["SIGNAL:pricing_page:85"],
 "first_touch_not_before": "2026-11-16T09:00:00Z", "owner": "alex.morgan@acmeco.example"}
```

Salesloft items carry `user_id` instead of `mailbox_id`. `provider_requests` holds what each adapter would send:

- Outreach (verified shape): `POST /api/v2/sequenceStates`, `Content-Type: application/vnd.api+json`, body `{"data": {"type": "sequenceState", "relationships": {"prospect": ..., "sequence": ..., "mailbox": ...}}}`.
- Salesloft (verified shape): `POST /v2/cadence_memberships?person_id=..&cadence_id=..&user_id=..`.

### Decision codes

`ENROL:<play>`, `EXCLUDE:{SUPPRESSED, BOUNCED, CUSTOMER, ACTIVE_IN_SEQUENCE, DEFER_REQUESTED, COOLDOWN}`, `HOLD:{OPEN_DEAL, RECENT_CONVERSATION}`, `REVIEW:{POSSIBLE_DUPLICATE, OWNER_CONFLICT, QUARANTINED_TEXT, PERSONAL_EMAIL, NO_OWNER, SENDER_DEPARTED, MAILBOX_MISSING, NO_SEQUENCE_FOR_TOOL, CADENCE_PERMISSION, PROVIDER_RECORD_MISSING, TIMEZONE_UNKNOWN}`, `WAITLIST:{ACCOUNT_CAP, SENDER_CAP}`, `NO_ACTION:LOW_SIGNAL`. The first failing gate decides. All failed gates are kept in the trace.

### Gong fact

```json
{"type": "defer_request", "value": "reach out again in three months",
 "quote": "Honestly, reach out again in three months and we can talk.",
 "affiliation": "External", "start_ms": 8000, "call_id": "7002", "source": "rules"}
```

Allowed types: next_step, competitor, objection_budget, defer_request, opt_out, pricing_question. Objections, defer, opt-out and pricing must come from an External speaker.

### Trace record (`decision_trace.jsonl`)

`{"seq", "ts", "event": "decision", "subject": "e_<hmac>", "decision", "gates_failed", "play", "play_reasons", "provider", "gong_calls", "policy_version", "prev_hash", "hash"}`. It holds no raw email and no transcript text. Other events: `gong_pulled`, `gong_extracted`, `model`, `plan_written`.

### Ledger record (`execution_ledger.jsonl`)

Events are `intent`, `done` (`how`: created, reconciled or reconciled_after_lost_response), `lost_response`, `skipped` (STATE_CHANGED), `failed`, `deferred` and `retry`. The key is `sha256(plan_sha256:item_id)[:32]`, so a different approved plan never collides with an old one.

## Why this shape

- **Provider-neutral plan, provider-specific adapters.** A team that moves from Salesloft to Outreach, or runs both after an acquisition, changes `engagement_tool` in the owners file, not the gates.
- **Gates before selection.** Play selection only runs for people who pass the consent and conflict gates, so a "better" play can never route around a suppression.
- **Reconcile, don't retry, after a lost write.** The fakes deliberately allow a second identical membership, because the docs I read don't promise that the API rejects one. Safety comes from the client.
