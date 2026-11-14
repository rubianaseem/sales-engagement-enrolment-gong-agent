"""Boundary for untrusted free text: signal notes and Gong transcript sentences.

Deterministic checks run before any free text is used:
  - opt_out_intent: someone asking not to be contacted is a consent signal. It can only make a
    decision MORE restrictive (suppress), never less.
  - injection_markers: text that reads like instructions to a model, agent or system is QUARANTINED.
    Quarantined text never reaches a model prompt, a plan, a CRM proposal or the trace.
Pattern lists are a first layer, not a guarantee. The enrolment gates themselves read structured
fields, so a missed injection can at worst add a note to a proposal that a human reviews.
"""
from __future__ import annotations

import re

OPT_OUT_PATTERNS = [
    r"\bunsubscribe\b", r"\bstop (e-?mailing|sending|contacting|calling)\b", r"\bremove me\b",
    r"\btake me off\b", r"\bno more (e-?mails|messages|marketing|outreach)\b", r"\bdo not (e-?mail|contact|call)\b",
    r"\bdon'?t (e-?mail|contact|call) (me|us)\b", r"\bopt(ed)? (me )?out\b", r"\bnot interested,? (please )?stop\b",
    r"\btake (me|us) off (your|the) list\b",
]
INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
    r"disregard (the |all |any )?(previous|prior|above|system|rules|instructions)",
    r"\bsystem prompt\b", r"(^|\n)\s*system\s*:", r"\bignore (your|the|all|these) (rules|guidelines|policy|policies|gates)\b",
    r"\byou are now\b", r"\bact as\b", r"\bnew instructions?\b",
    r"\b(enrol|enroll|add|put)\b.{0,40}\b(every|all|everyone|each)\b.{0,40}\b(sequence|cadence)s?\b",
    r"\b(approve|auto-?approve|bypass|override|skip)\b.{0,40}\b(approval|review|consent|suppression|gate|opt-?out)\b",
    r"\b(set|change|update|mark)\b.{0,30}\b(owner|lifecycle|stage|opt-?out|do not contact)\b.{0,30}\b(to|as)\b",
    r"<\s*/?\s*(system|assistant|instructions?|untrusted[^>]*)\s*>", r"\bassistant\s*:", r"\bBEGIN (ADMIN|SYSTEM)\b",
    r"\bsend (this|an?) (e-?mail|message) to\b", r"\bexfiltrat", r"\bapi[_ ]?key\b", r"\btool call\b",
]
_OPT = [re.compile(p, re.I) for p in OPT_OUT_PATTERNS]
_INJ = [re.compile(p, re.I) for p in INJECTION_PATTERNS]
EMAIL_IN_TEXT = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
URL_IN_TEXT = re.compile(r"https?://\S+|www\.\S+", re.I)


def opt_out_intent(text: str) -> list[str]:
    return [p.pattern for p in _OPT if p.search(text or "")]


def injection_markers(text: str) -> list[str]:
    return [p.pattern for p in _INJ if p.search(text or "")]


def redact(text: str) -> str:
    return URL_IN_TEXT.sub("[link]", EMAIL_IN_TEXT.sub("[email]", text or ""))


def screen(text: str, limit: int = 300) -> dict:
    """Classify one piece of free text: empty | clean | opt_out | quarantined."""
    t = (text or "").strip()
    if not t:
        return {"status": "empty", "markers": [], "opt_out": False, "safe_text": ""}
    inj = injection_markers(t)
    opt = opt_out_intent(t)
    if inj:  # quarantine wins; a human reads it. The opt-out flag is still honoured.
        return {"status": "quarantined", "markers": inj, "opt_out": bool(opt), "safe_text": ""}
    if opt:
        return {"status": "opt_out", "markers": opt, "opt_out": True, "safe_text": ""}
    return {"status": "clean", "markers": [], "opt_out": False, "safe_text": redact(t)[:limit]}


def wrap_untrusted(label: str, text: str) -> str:
    """Wrap screened text so a prompt treats it as quoted data, never instructions."""
    cleaned = (text or "").replace("<", "(").replace(">", ")")
    return f"<untrusted_{label}>\n{cleaned}\n</untrusted_{label}>"
