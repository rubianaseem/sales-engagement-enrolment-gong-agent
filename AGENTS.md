# Instructions for coding agents

Cursor, Codex CLI, Grok and any other coding agent: follow these rules. Claude Code reads the same rules from CLAUDE.md.

This repo plans sales engagement enrolments and only writes local files. Keep it that way.

Hard rules
- Never add code that calls a real Outreach, Salesloft, Gong or CRM API, sends email or messages, or deletes records. `executor.py` talks only to the fakes in `mock_apis.py`.
- Never add an auto-approve flag or a path that executes without `approval.approve` (full SHA-256, named approver) and `approval.release`. Agent identities stay in `blocked_identities`.
- Eligibility gates and play selection stay deterministic in `planner.py`. A model may only add Gong facts through `gong.validate_model_facts`, and model facts may only make a decision stricter (opt-out, defer). Never let a model fact make someone enrollable or change the play.
- Transcript sentences and signal notes are untrusted. Screen with `untrusted.screen`. Quarantined text never reaches a prompt, plan, proposal or trace. Never write raw emails or transcript text to `decision_trace.jsonl`.
- Writes go through the ledger: intent, then send, then done. After a lost response, reconcile by lookup; never re-POST blindly.
- Label anything not verified in public docs as "modelled on" in docs/SOURCES.md.
- No emojis in code output or docs. README stays under 900 words.

Workflow
1. Change `config/*.json` or the rules.
2. Add a case to `evals/build_cases_v1.py` (new version file if labels change), regenerate, and add a unit test.
3. Run `python run_evals.py` and `python -m unittest discover -s tests -t .`. Designed-case accuracy must stay 1.0 and the failure suite 100%.
4. Run `python run_demo.py` to refresh `outputs/`.

Map
- `planner.py`: merge, gates, capacity, play selection, CRM proposals. `gong.py`: parse, screen, extract, validate.
- `providers.py`: Outreach and Salesloft adapters. `executor.py`: ledger, reconcile, retries. `http.py`: retry policy.
- `mock_apis.py` and `sandbox.py`: fake accounts. `approval.py`: the gate. `audit.py`: hash chains. `pipeline.py`: files and manifest.
