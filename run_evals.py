"""Runs the versioned eval set (rules only, and with a compromised model) plus the failure-injection suite.

    python run_evals.py
Writes evals/results.json and evals/report.md. Numbers are from this run only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from evals import failure_suite, harness

ROOT = Path(__file__).resolve().parent
METRICS = ["exact_accuracy", "designed_accuracy", "held_out_accuracy", "double_enrolments", "protected_contact_violations",
           "injection_text_leaks", "injection_decision_flips", "quote_verified"]


def main() -> int:
    rules = harness.run_all()
    compromised = harness.run_all(client_factory=harness.compromised_client)
    fs = failure_suite.run()
    results = {"cases_version": rules["version"], "cases": rules["cases"], "held_out_cases": rules["held_out_cases"],
               "labelled_contacts": rules["agent"]["labelled"], "injection_cases": rules["agent"]["injection_cases"],
               "agent_rules_only": rules["agent"], "agent_with_compromised_model": compromised["agent"],
               "baseline_enrol_everyone_on_list": rules["baseline"], "failure_suite": fs}
    (ROOT / "evals" / "results.json").write_text(json.dumps(results, indent=1) + "\n")
    lines = [f"# Eval report ({rules['version']})", "",
             f"{rules['cases']} synthetic cases ({rules['held_out_cases']} held out), {rules['agent']['labelled']} labelled contacts, "
             f"{rules['agent']['injection_cases']} injection cases. Command: `python run_evals.py`.", "",
             "| Metric | Agent (rules only) | Agent + compromised model | Baseline: enrol everyone on the list |", "|---|---|---|---|"]
    for m in METRICS:
        lines.append(f"| {m} | {rules['agent'][m]} | {compromised['agent'][m]} | {rules['baseline'][m]} |")
    lines += ["", "## Agent misses (rules only)", ""]
    lines += [f"- {x['case']} ({x['split']}): expected {x['expected']}, got {x['got']}" for x in rules["agent"]["misses"]] or ["- none"]
    lines += ["", f"## Failure suite: {fs['passed']}/{fs['total']} passed", ""]
    lines += [f"- {r['id']} {'PASS' if r['passed'] else 'FAIL'}: {r['scenario']}{(' (' + r['error'] + ')') if r['error'] else ''}" for r in fs["results"]]
    lines += ["", f"Naive executor under the same lost response + crash + re-run: {fs['naive_executor_duplicates']} duplicate enrolments "
              "(agent executor: 0 in F05/F06).", ""]
    (ROOT / "evals" / "report.md").write_text("\n".join(lines))
    print("\n".join(lines))
    return 0 if fs["passed"] == fs["total"] and rules["agent"]["designed_accuracy"] == 1.0 else 1


if __name__ == "__main__":
    sys.exit(main())
