> This project now lives in https://github.com/rubianaseem/gtm-engineering

# Sales Engagement Enrolment + Gong Agent

**Turns intent signals and Gong call outcomes into a gated Outreach or Salesloft enrolment plan plus CRM note and task proposals. Built against public API docs and run against local mocks, it enrols nobody and writes nothing to your CRM.**

Built by Rubia Naseem, GTM Engineer (12+ yrs CRM/RevOps, HubSpot & Salesforce).

## The problem

"Auto-enrol scored leads into a sequence" is often the first sales engagement workflow a GTM team asks for, and it's where things quietly go wrong. Someone already in a cadence gets a second one, an open deal gets an SDR sequence, someone who said "take me off your list" on a recorded call keeps getting emails, and a retry after a timeout enrols the same person twice. The public docs show why these are design problems:

- Outreach enrolment is a `sequenceState` linking a prospect, a sequence and the sender's mailbox, with 10,000 requests per user per hour before a 429 ([common patterns](https://developers.outreach.io/api/common-patterns/), [getting started](https://developers.outreach.io/api/getting-started/)). "Who sends" is a decision.
- Salesloft only adds someone on a teammate's behalf for team cadences, the teammate's own cadence or an admin, and its 600-cost-per-minute limit is shared by every integration on the team ([cadence memberships](https://developers.salesloft.com/docs/api/cadence-memberships-create/), [rate limits](https://developers.salesloft.com/docs/platform/api-basics/rate-limits/)).
- Gong allows 3 calls per second and 10,000 per day, returns 429 with Retry-After and pages with a cursor (Gong public API v2 reference). Transcripts are outside free text, so I treat them as untrusted input.

I built this against public docs, not production accounts. Verified shapes and modelled assumptions are labelled in [docs/SOURCES.md](docs/SOURCES.md).

## What it does

- **Normalises and dedupes** contacts, signals and memberships. The most restrictive consent wins; possible duplicates and owner conflicts go to review.
- **Runs deterministic gates in a fixed order**, each with a reason code: suppression (CRM, list, opt-out text, engagement-tool `opted_out`, Gong), bounces, customers, active in any sequence, open deals, recent calls, defer requests, cooldown, signal strength, sender and mailbox, cadence permission, timezone, and account and sender caps.
- **Reads Gong calls** in the documented `/v2/calls/extensive` and `/v2/calls/transcript` shapes, quarantines injected instructions and extracts next steps, competitors, objections, defer requests and opt-outs, each quoting its exact sentence. Optional Claude adds facts only through a quote-verifying validator and can only make a decision stricter.
- **Proposes one provider-neutral plan** and renders it through an adapter as Outreach `sequenceStates` JSON:API or Salesloft `cadence_memberships` query parameters.
- **Executes only an approved plan** against mock APIs: Retry-After, backoff, an fsync'd idempotency ledger, lost-response reconciliation, crash resume and a live state re-check.
- **Leaves a trail**: hash-chained, pseudonymised decision trace (pattern from [agent-decision-log](https://github.com/rubianaseem/agent-decision-log)), review queue, CRM proposals and a brief.

## Where each step runs

1. **GitHub** stores the code. Clone it or download the ZIP.
2. **Your terminal** (Mac Terminal or the Cursor terminal) runs it on CSV and JSON exports, no API key needed. With `ANTHROPIC_API_KEY` set, Claude runs through the same code for transcript facts, behind the validator.
3. **You review** `review_queue.csv`, `enrolment_plan.csv` and `crm_proposals.csv`, then approve the plan by its SHA-256 as a named approver.
4. **In your real tools**, a person enrols from the released plan in Outreach or Salesloft and adds the approved notes and tasks in HubSpot or Salesforce.
5. **The agent performs no writes**: no real API calls, no sends, no CRM updates, no deletes.

## Guardrails and human in the loop

- Approval is bound to the plan's SHA-256, a named approver and a 24-hour expiry. One changed byte voids it, agent identities are refused, and there's no auto-approve flag.
- Snapshots older than 24 hours can't be approved or executed.
- The demo approval is simulated. It isn't permission to touch a real Outreach, Salesloft, Gong or CRM account.

## Quick start

```bash
git clone https://github.com/rubianaseem/sales-engagement-enrolment-gong-agent.git
cd sales-engagement-enrolment-gong-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt   # standard library only
python run_demo.py                # plan, approval refusals, mock execution
python run_evals.py               # 50-case eval + 26 failure scenarios
python -m unittest discover -s tests -t .
```

## Example output (synthetic sample, condensed from outputs/demo_transcript.txt)

```text
run run_42ef9765c04c: 33 candidates -> ENROL 7, EXCLUDE 11, HOLD 2, NO_ACTION 2, REVIEW 9, WAITLIST 2
  lucas.green@meadowsoft.example     EXCLUDE:SUPPRESSED
  noah.james@westerly.example        REVIEW:CADENCE_PERMISSION
  REFUSED (one edit after approval): file changed after approval (hash mismatch); approval is void
  resume: {'enrolled': 2, 'reconciled': 1, 'already_done': 3, 'skipped_state_changed': 1, ...}
  duplicate enrolments in mock accounts: 0
```

Measured with `python run_evals.py` on cases_v1 (50 cases, 56 labelled contacts): exact decision accuracy 0.929 against 0.321 for "enrol everyone on the list", double enrolments 0 against 9, protected-contact violations 2 against 17. Both violations are held-out paraphrases the rules missed (an opt-out and a defer request); held-out accuracy is 4 of 8. The failure suite passed 26 of 26, and a naive executor under the same lost response and crash created 4 duplicates. Full report: [docs/EVALUATION.md](docs/EVALUATION.md).

## Walk through it line by line

[docs/WALKTHROUGH.md](docs/WALKTHROUGH.md) covers the gate order, quote verification, provider adapters and the idempotent executor.

## More

[SETUP.md](SETUP.md) | [Architecture](docs/ARCHITECTURE.md) | [Evaluation](docs/EVALUATION.md) | [Details, costs, stack swaps and production gaps](docs/DETAILS.md) | [Sources](docs/SOURCES.md) | [CLAUDE.md](CLAUDE.md)

Portfolio architecture: [gtm-engineering-q1-showcase](https://github.com/rubianaseem/gtm-engineering-q1-showcase) (how the pieces fit), [agent-decision-log](https://github.com/rubianaseem/agent-decision-log) (logging layer) and [hubspot-mcp-slack-approval-agent](https://github.com/rubianaseem/hubspot-mcp-slack-approval-agent) (the Slack approval gate this plan could plug into).
