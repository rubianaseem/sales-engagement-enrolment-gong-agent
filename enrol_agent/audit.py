"""Hash-chained JSONL trail (same pattern as agent-decision-log, simplified for one run).

Each line holds prev_hash and hash = sha256(prev_hash + canonical JSON of the record without hash).
Editing, deleting or reordering a line breaks verify(). Records carry pseudonyms, never raw emails
or transcript text.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .util import canonical_json, sha256_bytes

GENESIS = "0" * 64


class AuditLog:
    def __init__(self, path, clock=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._last, self._seq = self._tail()

    def _tail(self):
        last, seq = GENESIS, 0
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    last, seq = rec["hash"], rec["seq"]
        return last, seq

    def append(self, record: dict) -> dict:
        self._seq += 1
        rec = {"seq": self._seq, "ts": self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"), **record, "prev_hash": self._last}
        rec["hash"] = sha256_bytes((self._last + canonical_json(rec)).encode())
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        self._last = rec["hash"]
        return rec


def verify(path) -> tuple[bool, str]:
    p = Path(path)
    if not p.exists():
        return False, "missing"
    prev, expected = GENESIS, 1
    for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        rec = json.loads(line)
        h = rec.pop("hash", None)
        if rec.get("prev_hash") != prev:
            return False, f"line {n}: prev_hash mismatch"
        if rec.get("seq") != expected:
            return False, f"line {n}: sequence gap"
        if sha256_bytes((prev + canonical_json(rec)).encode()) != h:
            return False, f"line {n}: hash mismatch"
        prev, expected = h, expected + 1
    return True, f"ok ({expected - 1} records)"
