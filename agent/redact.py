"""Strip credentials from text that can reach a log, a stored error or a client.

psycopg2 echoes a malformed DSN verbatim, and provider errors can repeat a request
header, so one bad value otherwise lands in every log line and error response.
"""
import re

_RULES = (
    # scheme://user:password@host — psycopg2 prints the whole string on a parse error
    (re.compile(r"([a-z][a-z0-9+.\-]*://)([^/\s:@]+):[^/\s@]*@", re.I),
     r"\1\2:[redacted]@"),
    # a userinfo without a password can still be a bare token
    (re.compile(r"([a-z][a-z0-9+.\-]*://)[^/\s:@]+@", re.I), r"\1[redacted]@"),
    (re.compile(r"(?i)\b(bearer|basic)\s+(?!\[redacted\])[A-Za-z0-9._~+/=-]+"),
     r"\1 [redacted]"),
    (re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|"
                r"password|passwd|apikey)\b\s*[=:]\s*(?!\[redacted\])[^\s&\"',;}]+"),
     r"\1=[redacted]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
     "[redacted-jwt]"),
    (re.compile(r"\b(sk-or-v1-|sk-ant-|sk-proj-|sk-|sb_secret_|sb_publishable_|sbp_|"
                r"hf_|ghp_|github_pat_|xox[baprs]-|gsk_|xai-|csk-|pplx-|AIza)"
                r"[A-Za-z0-9._-]{6,}"),
     r"\1[redacted]"),
)


def redact(value, limit: int | None = None) -> str:
    text = str(value)
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text if limit is None else text[:limit]
