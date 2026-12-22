"""Редактирование чувствительных значений перед записью локальной телеметрии."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import os
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit


REDACTED = "[REDACTED]"
_SENSITIVE_PARTS = (
    "authorization",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "password",
    "passwd",
    "secret",
    "token",
    "cookie",
    "credential",
)


def _sensitive_key(key: object) -> bool:
    normalized = str(key).lower().replace("-", "_")
    return any(part in normalized for part in _SENSITIVE_PARTS)


def _redact_url(value: str) -> str:
    """Удалить credentials из URL, не изменяя обычную строку."""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return value
    if not parsed.scheme or not parsed.netloc or (parsed.username is None and parsed.password is None):
        return value
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    return urlunsplit((parsed.scheme, f"{REDACTED}@{host}", parsed.path, parsed.query, parsed.fragment))


def redact(value: Any, *, redact_result_fields: bool = False) -> Any:
    """Вернуть JSON-совместимую копию без literal secrets и сырых результатов."""
    if isinstance(value, Mapping):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            string_key = str(key)
            if _sensitive_key(key) or (redact_result_fields and string_key.lower() in {"result", "output", "content", "rows"}):
                redacted[string_key] = REDACTED
            else:
                redacted[string_key] = redact(item, redact_result_fields=redact_result_fields)
        return redacted
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [redact(item, redact_result_fields=redact_result_fields) for item in value]
    if isinstance(value, str):
        return _redact_url(value)
    return value


def redact_diagnostic(value: str, *, secrets=()) -> str:
    """Clean process diagnostics before persisting or displaying them."""
    # Redact complete values before truncating, including tokens printed without
    # a key by a failed subprocess. Do not copy the environment into the report.
    sensitive_values = {item for key, item in os.environ.items() if item and _sensitive_key(key)}
    sensitive_values.update(item for item in secrets if isinstance(item, str) and item)
    for secret in sorted(sensitive_values, key=len, reverse=True):
        value = value.replace(secret, REDACTED)
    value = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', value)
    value = re.sub(
        r'(?im)\b(?:authorization|api[_-]?key|access[_-]?token|refresh[_-]?token|password|passwd|secret|token|cookie)\s*[:=][^\r\n]*',
        REDACTED, value,
    )
    value = re.sub(r'(?im)\bbearer\s+[^\r\n]*', REDACTED, value)
    lines = re.split(r'(\r\n|\r|\n)', value)
    for index in range(0, len(lines), 2):
        first = re.search(r'[a-zA-Z][a-zA-Z0-9+.-]*://', lines[index])
        # A credential URL may contain spaces or quotes in malformed userinfo.
        # Fail closed for the remainder of that line rather than tokenizing it.
        if first and any(marker in lines[index][first.start():] for marker in '@?#'):
            lines[index] = lines[index][:first.start()] + '<redacted-url>'
    return ''.join(lines)
