"""Passwörter und PINs in ganzen Sätzen dürfen nicht im Gedächtnis landen, Sätze über Passwörter schon."""

from __future__ import annotations

import pytest

from synapse_cls.core.sanitizer import detect_secrets


@pytest.mark.parametrize(
    "text",
    [
        "Mein Passwort für das WLAN ist Sommer2024",
        "password: hunter2abcXYZ",
        "DB_PASSWORD=hunter2abcXYZ",
        "Das Kennwort lautet „Blau!Kraut77“",
        "Die PIN meiner Bankkarte ist 4711",
    ],
)
def test_passwords_are_blocked_without_showing_them(text: str) -> None:
    findings = detect_secrets(text=text)
    assert [f.rule_id for f in findings] == ["PASSWORD"]
    assert text.split()[-1] not in repr(findings)


@pytest.mark.parametrize(
    "text",
    [
        "The password is sha256-hashed before it is stored",
        "Passwort: siehe Tresor",
        "Passwort: 1Password",
        "Das Datenbank-Passwort rotiert alle 90 Tage",
        "password: ${DB_PASSWORD_2}",
        "Der Sensor hängt an pin 1234",
        "Der Login-Dienst läuft auf Port 9443",
    ],
)
def test_sentences_about_passwords_stay_allowed(text: str) -> None:
    assert detect_secrets(text=text) == []
