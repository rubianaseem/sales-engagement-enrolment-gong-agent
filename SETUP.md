# Setup

## 1. Virtual environment and sample run

```bash
git clone https://github.com/rubianaseem/sales-engagement-enrolment-gong-agent.git
cd sales-engagement-enrolment-gong-agent
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt    # standard library only, nothing to install
python run_demo.py                 # writes outputs/sample_run and outputs/demo_transcript.txt
python run_evals.py                # writes evals/results.json and evals/report.md
python -m unittest discover -s tests -t .
```

You need Python 3.10 or newer, with `zoneinfo` and timezone data. On some Windows installs, `pip install tzdata` is needed.

## 2. The step-by-step CLI

The sample exports carry a fixed export time (2026-11-14 08:30 UTC), so pass `--now` to keep the snapshot fresh. With your own exports, leave it out.

```bash
N="--now 2026-11-14T10:00:00Z"
python agent.py plan    $N --out outputs                       # prints the run dir and the brief
python agent.py show    --run-dir outputs/run_<id>             # artifacts and SHA-256
python agent.py approve --run-dir outputs/run_<id> --artifact enrolment_plan.json --sha256 <hash> --approver sdr-manager $N
python agent.py release --run-dir outputs/run_<id> --artifact enrolment_plan.json $N
python agent.py execute --run-dir outputs/run_<id> $N --simulate-429 --simulate-lost-response --crash-after 3
python agent.py execute --run-dir outputs/run_<id> $N          # resumes; a third run sends zero writes
python agent.py verify  --run-dir outputs/run_<id>
```

`execute` only talks to the in-process fake Outreach and Salesloft accounts. Their state is saved in `mock_accounts_state.json`, so a resume in a new process sees what the last one wrote. `crm_proposals.csv` can be approved the same way, by `rubia` or `revops-lead`. Nothing in this repo applies it.

## 3. Optional Claude

```bash
pip install -r requirements-claude.txt
cp .env.example .env    # add ANTHROPIC_API_KEY, then: export $(grep -v '^#' .env | xargs)
```

With a key set, `plan` sends each call's screened transcript sentences to Claude and asks for structured facts. Only facts whose quote is a verbatim sentence from that call, with the right speaker and an allowed type, are kept. A model-found opt-out or defer request can make a decision stricter. Nothing from the model can make a contact enrollable. Quarantined sentences are never sent. If the model is rate-limited or down, the run falls back to rules, and the trace records why. The live Claude path hasn't been exercised here. Tests use scripted clients, including a compromised one.

## 4. Real data sources (described, not used by this repo)

Map your exports to the sample columns:

| File | Source | Columns used |
|---|---|---|
| `sample_crm_contacts.csv` | HubSpot or Salesforce contact export | contact_id, email, names, company_domain, owner_email, lifecycle_stage, account_type, open_deal_id, email_opt_out, hard_bounced, timezone, country, last_sequence_finished_at, outreach_prospect_id or salesloft_person_id, updated_at |
| `sample_signals.csv` | Intent, product or web signal export | signal_id, email, signal_type, score, occurred_at, source, note |
| `sample_memberships.csv` | Engagement tool export of current sequence/cadence memberships | provider, email, sequence_name, state |
| `sample_owners.csv` | Users | owner_email, status, engagement_tool, outreach_mailbox_id, salesloft_user_id |
| `sample_suppression.csv` | Do-not-contact list | type (email or domain), value |
| `sample_gong_*.json` | Gong `/v2/calls/extensive` and `/v2/calls/transcript` responses | metaData, parties, content.trackers, callTranscripts |

Access each tool would need if you built a live read path (not built here):

- **Outreach**: create an Outreach app and use its API access tab to set redirect URIs and OAuth scopes. Development credentials are issued straight away. Production credentials need the publishing review. Scopes follow a `resource.read` / `resource.write` / `resource.all` pattern, and a missing scope returns 403. For this workflow you would read prospects, sequences, mailboxes and sequence states, and nothing more until writes are approved. Check the exact scope names in Outreach's OAuth docs.
- **Salesloft**: register an OAuth app (authorization code or client credentials) or use an API key, per Salesloft's API Basics pages. Keep it read-only for people and cadence memberships. Remember that the 600-cost-per-minute budget is shared with every other integration on the team.
- **Gong**: a tech admin creates an API key (access key and secret) under Admin center > Settings > API. Set an expiry and Trusted IPs. With OAuth, the endpoints used here need `api:calls:read:extensive` and `api:calls:read:transcript`. Don't request media URL scopes.

Keep secrets in a secrets manager, not `.env`, and keep any write scope off until a person has approved a specific plan.

## 5. Extending with Cursor, Claude Code, Codex CLI or Grok

Every coding agent reads the same rules: `CLAUDE.md` for Claude Code, and `AGENTS.md` for Cursor, Codex CLI, Grok and others. Good first prompts:

- "Add a `signal_type` called `pricing_calculator` that maps to `high_intent_pricing`, add an eval case and a unit test."
- "Add a gate that holds contacts whose account is in an active renewal, using a new `renewal_open` column. Put it after OPEN_DEAL."
- "Write a read-only live client for Gong behind the same `request()` interface as `MockGong`, with no write methods."

Ask for a failing test first, then the change, then `python run_evals.py`.

## 6. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `REFUSED: snapshot is N hours old` | Exports are older than 24 hours. Re-export, or pass `--now` for the sample. |
| `REFUSED: hash does not match` | You edited a file or copied the hash wrong. Run `show` and use the full 64-character hash. |
| `REFUSED: approval expired` | More than 24 hours since approval. Review and approve again. |
| Many `REVIEW:TIMEZONE_UNKNOWN` | Contacts in multi-timezone countries with no timezone. Fill the field or extend `country_single_tz`. |
| `ZoneInfoNotFoundError` | No tz database. Run `pip install tzdata`. |
| `SIMULATED CRASH` | Expected with `--crash-after`. Run `execute` again to resume. |
| Claude never used | `ANTHROPIC_API_KEY` isn't exported in this shell, or `anthropic` isn't installed. The run prints which mode it used. |
