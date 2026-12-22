"""Fuzz sözlüğünün son süzmesi (ADR 0034; W9'da Windows .NET IL için de, ADR 0047 §6).

Denenen girdiler olay günlüğüne açık yazılır: sır kalıbına uyan sabitler sözlüğe girmez. Tekrarlarda ilk
kaynak kalır (Android'de DEX, native'den önce gelir), sıra korunur, üst sınır `MAX_CONSTANTS`.
"""

from __future__ import annotations

from aegis.core.hints import InputConstant
from aegis.static.android_rules.constants import MAX_CONSTANTS
from aegis.static.secrets import SecretScanner, SecretSource


def dictionary(found: list[InputConstant], scanner: SecretScanner) -> tuple[InputConstant, ...]:
    """Yinelenenler ve sır kalıbına uyanlar çıkarılır."""
    unique = {c.value: c for c in reversed(found)}  # aynı değerde ilk kaynak kalır
    secrets = {h.value for h in scanner.hits([SecretSource("", "", v) for v in unique])}
    kept = [unique[v] for v in dict.fromkeys(c.value for c in found) if not any(s in v for s in secrets)]
    return tuple(kept[:MAX_CONSTANTS])
