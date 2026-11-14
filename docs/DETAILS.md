# Details

## How this runs today (and what production would add)

| Capability | Status |
|---|---|
| Ingest, merge, gates, play selection, capacity, timezone windows | Implemented and tested locally on synthetic data |
| Gong parsing, sentence screening, rule-based facts, tracker-to-quote mapping | Implemented and tested locally on synthetic Gong-shaped JSON |
| Optional Claude fact extraction with quote validator | Implemented. Tested with scripted clients (including a compromised one); live API not exercised |
| Outreach and Salesloft request shapes | Implemented from public docs. Never sent to a real API |
| Executor: ledger, Retry-After, backoff, reconcile, crash resume, live re-check | Implemented and tested against in-process mocks only |
| Lookups used for reconciliation (filters and paging) | Modelled on the docs' general patterns, not verified against a live account |
| Mock rate limits | Outreach and Gong from documented limits; the Salesloft 429 response is modelled |
| CRM notes, tasks and opt-out change | Proposed CSV only. A person applies them in HubSpot or Salesforce |
| Approval UI | CLI with SHA-256. Production would use a Slack approval bound to the same hash ([hubspot-mcp-slack-approval-agent](https://github.com/rubianaseem/hubspot-mcp-slack-approval-agent)) |
| Decision log | Local hash-chained JSONL. Production would stream to a warehouse ([agent-decision-log](https://github.com/rubianaseem/agent-decision-log)) |
| Production-proven | Nothing in this repo is production-proven |

Production would also add:

- Read-only live pulls with freshness checks instead of CSV exports.
- A webhook or poller (Salesloft recommends a cursor poller on `updated_at`) so membership state is current.
- Per-mailbox sending schedules checked against `first_touch_not_before`.
- Secrets in a manager.
- A named owner for each config file.
- Alerts when the review queue or deferred items grow.

## API cost assumptions

No account, billing or pricing data was used. With no API key there is no model cost. With Claude enabled, there is one call per Gong call that has clean sentences. The prompt is a short system message plus the call's sentences, so cost scales with transcript length. A 30-minute call can be several thousand input tokens. Check current pricing for your model on Anthropic's site, and consider sending only the External speaker's sentences to cut tokens.

The API budgets below come from the docs, not from spend:

| Tool | Budget (documented) | Calls per run here |
|---|---|---|
| Gong | 3/second, 10,000/day per company | 2 per page (extensive + transcript). The sample needs 6 pages at page size 2 |
| Outreach | 10,000/hour per user | Per item: 1 live lookup + 1 create (+1 lookup if reconciling) |
| Salesloft | 600 cost/minute per team, shared with other integrations | Same pattern. High page numbers cost more, so the lookups stay on page 1-2 |

## Stack swap

| Piece | Here | Swap for |
|---|---|---|
| CRM | HubSpot/Salesforce-shaped CSV | Salesforce Lead/Contact export or HubSpot API read |
| Signals | CSV | Product analytics, G2/Bombora exports, web visits via your warehouse |
| Engagement | Outreach and Salesloft adapters | Apollo, HubSpot Sequences or Outplay, via a new adapter class |
| Conversation intelligence | Gong v2 shapes | Chorus, Clari Copilot or Outreach Kaia, by mapping to the same fact contract |
| Approval | CLI + SHA-256 | Slack interactive message bound to the hash |
| Orchestration | Python CLI | n8n or a scheduler calling `plan`, with execute kept manual |
| Model | Claude (optional) | Any model behind `llm.py` with the same validator |

## Customise for your stack

- `config/policy.json`: thresholds, cooldown, recent-call and defer windows, caps, business hours, active states per tool, customer types, personal domains, competitors, single-timezone countries.
- `config/sequences.json`: signal-to-play mapping, play priority, and sequence or cadence ids per tool. Mark personal cadences with `team_cadence: false` and `owner_user_id`.
- `config/approvers.json`: who may approve the plan and the CRM proposals, plus the blocked identities.

## Trade-offs

- **Recent conversations hold rather than enrol.** That's conservative. Some teams want a post-call sequence owned by the AE. Make that a separate play with the AE as sender.
- **Personal email goes to review.** In the UK and EU, prospecting a personal address raises a lawful-basis question. That's a policy setting, not legal advice.
- **Rules miss paraphrases.** The held-out cases show it: a paraphrased opt-out and a paraphrased defer were both enrolled. A validated model can catch these, since model facts may tighten decisions. I left the default rules-only so the safety floor doesn't depend on a model.
- **A rep mentioning a competitor counts as a competitor fact.** Held-out case H07 shows this is wrong. A fix would require an External speaker for competitor facts. I've left it as a measured, documented miss rather than tuning to the held-out set.
