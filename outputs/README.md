# Outputs

`run_demo.py` writes `sample_run/` and `demo_transcript.txt`. All data is synthetic.

| File | What it is | Approvable |
|---|---|---|
| `enrolment_plan.json` | Provider-neutral plan plus the exact Outreach/Salesloft request shapes | Yes |
| `enrolment_plan.csv` | The same plan, readable | No |
| `decisions.csv` | One row per candidate with its decision code | No |
| `review_queue.csv` | Holds and reviews with what to check | No |
| `crm_proposals.csv` | Notes, tasks and property changes from Gong facts | Yes |
| `brief.md` | Run summary | No |
| `decision_trace.jsonl` | Hash-chained, pseudonymised trace | No |
| `approvals.jsonl`, `released/` | Approval records and released files | - |
| `execution_ledger.jsonl`, `execution_report.csv` | Mock execution ledger (only after execute) | - |
| `mock_accounts_state.json` | State of the fake Outreach/Salesloft accounts | - |
