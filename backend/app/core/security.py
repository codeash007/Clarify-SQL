from __future__ import annotations

import hashlib
import re
import time
from collections import defaultdict, deque

_INJECTION_PATTERNS = [
    re.compile(r"(?i)ignore\s+(all\s+|previous\s+|above\s+)?instructions"),
    re.compile(r"(?i)system\s+prompt"),
    re.compile(r"(?i)reveal\s+(your\s+)?(api[_\s-]?key|password|secret|credentials|env)"),
    re.compile(r"(?i);\s*(drop|delete|insert|update|alter|create|truncate|grant|revoke)\b"),
    re.compile(r"(?i)\b(drop|truncate|alter)\s+table\b"),
    re.compile(r"(?i)\bdelete\s+from\b"),
    re.compile(r"(?i)\binsert\s+into\b"),
    re.compile(r"(?i)\bupdate\s+\w+\s+set\b"),
    re.compile(r"(?i)\bpg_read_file\b|\bpg_sleep\b|\bcopy\s+.*from\s+program\b|\bload_extension\b"),
    re.compile(r"(?i)\battach\s+database\b|\bpragma\b"),
    re.compile(r"(?i)\binformation_schema\b|\bpg_catalog\b|\bsqlite_master\b"),
]


def detect_prompt_injection_or_unsafe_intent(text: str) -> str | None:
    """Detect obvious prompt-injection or destructive SQL attempts in raw user input."""
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return "Request appears to contain unsafe database instructions or a prompt-injection attempt. Only read-only analytical questions over approved tables are allowed."
    return None


def hash_sql(sql: str) -> str:
    return hashlib.sha256(sql.strip().encode("utf-8")).hexdigest()[:16]


class InMemoryRateLimiter:
    """Simple sliding-window per-key rate limiter for API protection."""

    def __init__(self, max_requests: int = 60, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket = self._buckets[key]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        return True
