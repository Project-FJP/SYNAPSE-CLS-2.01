from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from synapse_cls.models import ContextMetadata, SemanticTriple


@dataclass(frozen=True, slots=True)
class SecretFinding:
    """Befund eines erkannten Secrets ohne Speicherung des Klartextwertes."""

    rule_id: str
    field_name: str


_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "example",
    "placeholder",
    "changeme",
    "dummy",
    "your_",
    "xxxx",
    "****",
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "PRIVATE_KEY_BLOCK",
        re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----"
        ),
    ),
    ("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    (
        "GITHUB_TOKEN",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{22,}\b"),
    ),
    (
        "OPENAI_ANTHROPIC_KEY",
        re.compile(r"\bsk-(?:ant-api03-|proj-)?[A-Za-z0-9_-]{24,}\b"),
    ),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("STRIPE_LIVE_KEY", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b")),
    (
        "BEARER_JWT_TOKEN",
        re.compile(r"\bBearer\s+eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    ),
)

_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(?:api_key|api_secret|client_secret|access_token|auth_token|db_password|private_token)"
    r"\s*[:=]\s*[\"']?([^\s\"'`;,]{20,})[\"']?"
)

# Passwörter in ganzen Sätzen: "Passwort für das WLAN ist …", "password: …". Der Wert muss direkt folgen.
_PASSWORD_RE = re.compile(
    r"(?i)(?:\b|_)(?:passwor[dt]|passwd|pwd|kennwort|passphrase)"
    r"(?:\s+(?:für|fuer|for|of|von|vom|zu|zum|zur)\s+[^:=\n.]{1,40}?)?"
    r"(?:\s*[:=]\s*|\s+(?:ist|lautet|is)\s+)[\"'`„“]?([^\s\"'`“”]{6,})"
)
# Kein Passwort, sondern eine Aussage darüber: "password is sha256-hashed", "Passwort: 1Password".
_NOT_A_PASSWORD_RE = re.compile(r"(?i)^(?:\$\{|<|https?:|sha-?\d|md5|bcrypt|argon2|pbkdf2|aes-?\d|rsa-?\d|base64|1password)")
# Nur groß geschrieben, damit Steckerbelegungen ("pin 1234") nicht gemeint sind.
_PIN_RE = re.compile(r"\bPIN\b[^.:=\n\d]{0,40}?(?:\s*[:=]\s*|\s+(?:ist|lautet|is)\s+)\d{4,8}\b")

_CARD_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9_./:-])\d(?:[\s-]?\d){12,18}(?![A-Za-z0-9_./:-])")
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:[\s-]?[A-Z0-9]{4}){3,7}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)\+\d{1,3}[\s.-]?\(?\d{2,4}\)?[\s.-]\d{3,4}(?:[\s.-]?\d{3,4})+\b"
)


def _scan_string(value: str, field_name: str, seen: set[tuple[str, str]], out: list[SecretFinding]) -> None:
    if not value:
        return
    for rule_id, pattern in _SECRET_PATTERNS:
        if pattern.search(value):
            key = (rule_id, field_name)
            if key not in seen:
                seen.add(key)
                out.append(SecretFinding(rule_id=rule_id, field_name=field_name))

    for match in _ASSIGNMENT_RE.finditer(value):
        captured = match.group(1)
        low = captured.lower()
        if captured.startswith(("${", "<")) or any(m in low for m in _PLACEHOLDER_MARKERS):
            continue
        key = ("SECRET_ASSIGNMENT", field_name)
        if key not in seen:
            seen.add(key)
            out.append(SecretFinding(rule_id="SECRET_ASSIGNMENT", field_name=field_name))
            break

    key = ("PASSWORD", field_name)
    if key not in seen and _contains_password(value):
        seen.add(key)
        out.append(SecretFinding(rule_id="PASSWORD", field_name=field_name))


def _contains_password(value: str) -> bool:
    for match in _PASSWORD_RE.finditer(value):
        candidate = match.group(1)
        if _NOT_A_PASSWORD_RE.match(candidate) or any(m in candidate.lower() for m in _PLACEHOLDER_MARKERS):
            continue
        # Ohne Ziffer neben Buchstaben ist es meist ein normales Wort ("Passwort: siehe Tresor").
        if any(c.isdigit() for c in candidate) and any(c.isalpha() for c in candidate):
            return True
    return _PIN_RE.search(value) is not None


def _scan_nested(obj: Any, prefix: str, seen: set[tuple[str, str]], out: list[SecretFinding]) -> None:
    if obj is None:
        return
    if isinstance(obj, str):
        _scan_string(obj, prefix, seen, out)
    elif isinstance(obj, Mapping):
        for k, v in obj.items():
            _scan_string(str(k), f"{prefix}.{k}", seen, out)
            _scan_nested(v, f"{prefix}.{k}", seen, out)
    elif isinstance(obj, Sequence) and not isinstance(obj, bytes | bytearray):
        for idx, item in enumerate(obj):
            _scan_nested(item, f"{prefix}[{idx}]", seen, out)


def detect_secrets(
    *,
    text: str | None = None,
    symbols: Sequence[str] | Mapping[str, Any] | None = None,
    triples: Sequence[SemanticTriple] | None = None,
    context: ContextMetadata | None = None,
    extra_texts: Mapping[str, Any] | None = None,
) -> list[SecretFinding]:
    """Prüft Schreib-Payloads auf harte Secrets (API-Keys, Private Keys, Tokens, erkennbare Passwörter und PINs)."""
    seen: set[tuple[str, str]] = set()
    findings: list[SecretFinding] = []

    if text is not None:
        _scan_string(text, "text", seen, findings)

    if symbols is not None:
        _scan_nested(symbols, "symbols", seen, findings)

    if triples:
        for idx, tr in enumerate(triples):
            _scan_string(tr.subject, f"triples[{idx}].subject", seen, findings)
            _scan_string(tr.predicate, f"triples[{idx}].predicate", seen, findings)
            _scan_string(tr.object, f"triples[{idx}].object", seen, findings)

    if context is not None:
        if context.location is not None:
            _scan_string(context.location, "context.location", seen, findings)
        if context.session_id is not None:
            _scan_string(context.session_id, "context.session_id", seen, findings)
        if context.extra:
            _scan_nested(context.extra, "context.extra", seen, findings)

    if extra_texts:
        for field_name, val in extra_texts.items():
            _scan_nested(val, str(field_name), seen, findings)

    return findings


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    if len(set(digits)) == 1:
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def redact_pii_text(text: str) -> tuple[str, tuple[str, ...]]:
    """Schwärzt opt-in sensible PII-Muster (Karte, IBAN, E-Mail, Telefon) ohne Dev-Daten zu verstümmeln."""
    if not text:
        return text, ()

    categories: set[str] = set()
    result = text

    def _replace_card(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = "".join(ch for ch in raw if ch.isdigit())
        if _luhn_valid(digits):
            categories.add("CARD")
            return "[REDACTED:CARD]"
        return raw

    def _replace_iban(match: re.Match[str]) -> str:
        raw = match.group(0)
        alnum = "".join(ch for ch in raw if ch.isalnum())
        if 15 <= len(alnum) <= 34:
            categories.add("IBAN")
            return "[REDACTED:IBAN]"
        return raw

    def _replace_email(match: re.Match[str]) -> str:
        categories.add("EMAIL")
        return "[REDACTED:EMAIL]"

    def _replace_phone(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = "".join(ch for ch in raw if ch.isdigit())
        if 8 <= len(digits) <= 15:
            categories.add("PHONE")
            return "[REDACTED:PHONE]"
        return raw

    result = _CARD_CANDIDATE_RE.sub(_replace_card, result)
    result = _IBAN_RE.sub(_replace_iban, result)
    result = _EMAIL_RE.sub(_replace_email, result)
    result = _PHONE_RE.sub(_replace_phone, result)
    return result, tuple(sorted(categories))


def redact_triples_pii(
    triples: Sequence[SemanticTriple],
) -> tuple[list[SemanticTriple], tuple[str, ...]]:
    """Wendet opt-in PII-Schwärzung auf strukturierte Tripel an."""
    cats: set[str] = set()
    out: list[SemanticTriple] = []
    for tr in triples:
        subj, sc = redact_pii_text(tr.subject)
        pred, pc = redact_pii_text(tr.predicate)
        obj, oc = redact_pii_text(tr.object)
        cats.update(sc)
        cats.update(pc)
        cats.update(oc)
        out.append(
            SemanticTriple(
                subject=subj or tr.subject,
                predicate=pred or tr.predicate,
                object=obj or tr.object,
                source_episode_ids=tr.source_episode_ids,
                confidence=tr.confidence,
            )
        )
    return out, tuple(sorted(cats))


def redact_symbols_pii(
    symbols: Sequence[str] | Mapping[str, Any],
) -> tuple[list[str] | dict[str, Any], tuple[str, ...]]:
    """Wendet opt-in PII-Schwärzung auf Symbol-Listen oder -Mappings an."""
    cats: set[str] = set()
    if isinstance(symbols, Mapping):
        clean_map: dict[str, Any] = {}
        for k, v in symbols.items():
            if isinstance(v, str):
                rv, vc = redact_pii_text(v)
                cats.update(vc)
                clean_map[str(k)] = rv
            elif isinstance(v, Sequence) and not isinstance(v, str | bytes | bytearray):
                items: list[Any] = []
                for item in v:
                    if isinstance(item, str):
                        ri, ic = redact_pii_text(item)
                        cats.update(ic)
                        items.append(ri)
                    else:
                        items.append(item)
                clean_map[str(k)] = items
            else:
                clean_map[str(k)] = v
        return clean_map, tuple(sorted(cats))

    clean_list: list[str] = []
    for item in symbols:
        ri, ic = redact_pii_text(str(item))
        cats.update(ic)
        clean_list.append(ri)
    return clean_list, tuple(sorted(cats))
