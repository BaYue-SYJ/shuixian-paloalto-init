"""Persistent audit log for PA-Init. Passwords and obvious secrets are redacted."""
from __future__ import annotations
import json, re, threading
from datetime import datetime
from pathlib import Path

_SECRET_PATTERNS = [
    (re.compile(r'(?i)(password|passwd|passphrase|api[-_ ]?key|token)\s*([:=]\s*)(\S+)'), r'\1\2[REDACTED]'),
    (re.compile(r'(?i)(phash\s+)\S+'), r'\1[REDACTED]'),
    (re.compile(r'(?i)(\bpassword\b\s+)\S+'), r'\1[REDACTED]'),
    (re.compile(r'(?i)(private[-_ ]?key\s*[:=]\s*)\S+'), r'\1[REDACTED]'),
]

def redact(text: str) -> str:
    value = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        value = pattern.sub(replacement, value)
    return value

class AuditLogger:
    def __init__(self, root=None):
        self.root = Path(root) if root else Path(__file__).resolve().parent.parent / "logs"
        self.root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.session_id = stamp
        self.text_path = self.root / f"PA-Init_{stamp}.log"
        self.jsonl_path = self.root / f"PA-Init_{stamp}.jsonl"
        self._lock = threading.Lock()
        self.write("SESSION", "INFO", f"PA-Init session started: {stamp}")

    def write(self, event, level, message, **fields):
        now = datetime.now().astimezone().isoformat(timespec="milliseconds")
        safe_message = redact(message)
        # Native configuration output can contain hashes, certificates and private-key material.
        # Keep an audit marker rather than duplicating full configuration payloads in logs.
        if "<config" in safe_message.lower() or "<?xml" in safe_message.lower():
            safe_message = "[XML configuration payload omitted from audit log; see exported backup file]"
        safe_fields = {k: redact(v) if isinstance(v, (str, int, float, bool)) else "[OMITTED]" for k,v in fields.items()}
        record = {"timestamp": now, "session_id": self.session_id,
                  "event": event, "level": level, "message": safe_message, **safe_fields}
        with self._lock:
            with self.text_path.open("a", encoding="utf-8") as f:
                f.write(f"[{now}] [{level}] [{event}] {safe_message}\n")
            with self.jsonl_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
