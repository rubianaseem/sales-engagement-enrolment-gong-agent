"""Shared helpers: dates, hashing, CSV/JSON IO, pseudonyms."""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path

DATE_FORMATS = (
    "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y",
)
DEMO_PSEUDONYM_KEY = "demo-key-not-secret-change-me"


def parse_dt(value) -> datetime | None:
    """Parse the date formats seen in CRM and engagement exports. Returns aware UTC or None.

    Slash dates are day/month/year (UK exports). Unparseable values return None; callers
    record a data-quality note instead of guessing.
    """
    if value is None:
        return None
    v = str(value).strip()
    if not v:
        return None
    if "T" in v and "." in v:  # 2026-11-01T09:00:00.000Z or .000000+00:00
        head, _, tail = v.partition(".")
        tz = ""
        for sep in ("Z", "+", "-"):
            if sep in tail:
                tz = tail[tail.index(sep):]
                break
        v = head + tz
    for fmt in DATE_FORMATS:
        try:
            dt = datetime.strptime(v, fmt)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return None


def iso(dt: datetime | None) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else ""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def pseudonym(value: str, kind: str = "email") -> str:
    """Keyed HMAC pseudonym so traces can be joined without storing raw emails.

    The key comes from ENROL_PSEUDONYM_KEY. The demo key is public and only fit for synthetic data.
    """
    key = os.environ.get("ENROL_PSEUDONYM_KEY") or DEMO_PSEUDONYM_KEY
    digest = hmac.new(key.encode(), f"{kind}:{(value or '').strip().lower()}".encode(), hashlib.sha256).hexdigest()
    return f"{kind[:1]}_{digest[:16]}"


def read_csv(path) -> list[dict]:
    """Read a CSV, skipping leading '#' comment lines (the samples start with '# SYNTHETIC DATA')."""
    text = Path(path).read_text(encoding="utf-8-sig")
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    out = []
    for row in csv.DictReader(io.StringIO("\n".join(lines))):
        out.append({(k or "").strip(): (v if v is not None else "").strip() for k, v in row.items()})
    return out


def write_csv(path, rows: list[dict], fields: list[str]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in fields})


def write_json(path, obj) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def truthy(value) -> bool | None:
    """Messy yes/no values. None when blank or unrecognised."""
    if value is None:
        return None
    v = str(value).strip().lower()
    if v in {"true", "yes", "y", "1", "x", "opted out", "unsubscribed", "bounced", "hard"}:
        return True
    if v in {"false", "no", "n", "0", "soft"}:
        return False
    return None


def norm_email(value: str) -> str:
    v = (value or "").strip().strip("<>").lower()
    if v.startswith("mailto:"):
        v = v[7:]
    return v.replace(" ", "")
