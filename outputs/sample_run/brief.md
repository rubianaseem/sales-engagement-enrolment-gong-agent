# Enrolment brief (run_42ef9765c04c)

Generated 2026-11-14T10:00:00Z from a snapshot exported 2026-11-14T08:30:00Z. Synthetic data. Proposed only; nothing was enrolled.

## Decisions

- ENROL:competitive_displacement: 2
- ENROL:event_follow_up: 1
- ENROL:high_intent_pricing: 3
- ENROL:trial_assist: 1
- EXCLUDE:ACTIVE_IN_SEQUENCE: 2
- EXCLUDE:BOUNCED: 1
- EXCLUDE:COOLDOWN: 1
- EXCLUDE:CUSTOMER: 1
- EXCLUDE:DEFER_REQUESTED: 1
- EXCLUDE:SUPPRESSED: 5
- HOLD:OPEN_DEAL: 1
- HOLD:RECENT_CONVERSATION: 1
- NO_ACTION:LOW_SIGNAL: 2
- REVIEW:CADENCE_PERMISSION: 1
- REVIEW:MAILBOX_MISSING: 1
- REVIEW:OWNER_CONFLICT: 1
- REVIEW:PERSONAL_EMAIL: 1
- REVIEW:POSSIBLE_DUPLICATE: 1
- REVIEW:PROVIDER_RECORD_MISSING: 1
- REVIEW:QUARANTINED_TEXT: 1
- REVIEW:SENDER_DEPARTED: 1
- REVIEW:TIMEZONE_UNKNOWN: 1
- WAITLIST:ACCOUNT_CAP: 1
- WAITLIST:SENDER_CAP: 1

Protected contacts kept out of sequences: 10.

## Proposed enrolments

- outreach: 4
- salesloft: 3

## Gong

- Calls parsed: 6; transcript sentences quarantined: 1; Gong 429 retries: 1
- CRM proposals: 8 (notes, tasks, property changes). Review crm_proposals.csv.
- External participants not in the CRM export: 1

## Next steps

1. Read review_queue.csv and enrolment_plan.csv.
2. Approve enrolment_plan.json by its SHA-256 as a named approver, then release it.
3. Execute against the mock APIs (`agent.py execute`). For real tools, a person enrols from the released plan.
