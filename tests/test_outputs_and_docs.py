import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from enrol_agent.audit import verify
from enrol_agent.pipeline import run_plan

from .helpers import NOW, ROOT

EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u2705\u274C]")


class TestOutputs(unittest.TestCase):
    def test_trace_has_no_raw_emails_or_transcript_text(self):
        with tempfile.TemporaryDirectory() as t:
            rd = run_plan(t, NOW)
            trace = (rd / "decision_trace.jsonl").read_text()
            self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.example", trace))
            self.assertNotIn("Ignore previous", trace)
            self.assertTrue(verify(rd / "decision_trace.jsonl")[0])
            m = json.loads((rd / "manifest.json").read_text())
            self.assertEqual({k for k, v in m["artifacts"].items() if v["approvable"]}, {"enrolment_plan.json", "crm_proposals.csv"})

    def test_cli_has_no_auto_approve(self):
        src = (ROOT / "agent.py").read_text().lower()
        self.assertNotIn("auto-approve", src.replace("there is no auto-approve option", ""))
        self.assertNotIn("--yes", src)

    def test_cli_refuses_execute_before_release(self):
        with tempfile.TemporaryDirectory() as t:
            out = subprocess.run([sys.executable, "agent.py", "plan", "--now", "2026-11-14T10:00:00Z", "--out", t], cwd=ROOT, capture_output=True, text=True)
            rd = re.search(r"run dir: (\S+)", out.stdout).group(1)
            ex = subprocess.run([sys.executable, "agent.py", "execute", "--run-dir", rd, "--now", "2026-11-14T10:00:00Z"], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(ex.returncode, 2)
            self.assertIn("REFUSED", ex.stdout)


class TestDocs(unittest.TestCase):
    def test_readme_length_and_bio(self):
        text = (ROOT / "README.md").read_text()
        self.assertLessEqual(len(text.split()), 900)
        self.assertIn("Built by Rubia Naseem, GTM Engineer (12+ yrs CRM/RevOps, HubSpot & Salesforce).", text)

    def test_no_emojis_in_docs(self):
        for p in [ROOT / "README.md", ROOT / "SETUP.md", ROOT / "CLAUDE.md", ROOT / "AGENTS.md", *(ROOT / "docs").glob("*.md")]:
            self.assertIsNone(EMOJI.search(p.read_text()), p.name)

    def test_sample_files_marked_synthetic(self):
        for p in ROOT.glob("sample_*.csv"):
            self.assertTrue(p.read_text().startswith("# SYNTHETIC DATA"), p.name)


if __name__ == "__main__":
    unittest.main()
