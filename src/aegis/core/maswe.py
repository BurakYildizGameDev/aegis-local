"""Kural → OWASP MASWE zayıflık numarası (MASWE v1.0.0, ADR 0101).

Numara, bulgunun tuttuğu en yakın zayıflıktır. Karşılığı tartışmalı kural bilerek listede yoktur (gerekçeler
ADR 0101'de). MASWE yalnız mobil uygulamalar içindir: aynı kural Windows'ta çalışsa da numara verilmez.
"""

from __future__ import annotations

from typing import Final

from aegis.core.models import Platform

MOBILE: Final = frozenset({Platform.ANDROID.value, Platform.IOS.value})

_BY_WEAKNESS: Final[dict[str, tuple[str, ...]]] = {
    # Özel depolamada şifresiz hassas veri (zayıf dosya izni, geniş FileProvider, zayıf Keychain düzeyi dahil)
    "MASWE-0001": (
        "PRIV-STORE-001",
        "STATIC-AND-009",
        "STATIC-AND-CODE-009",
        "STATIC-IOS-008",
        "STATIC-IOS-014",
    ),
    "MASWE-0002": ("STATIC-IOS-013",),  # paylaşılan depolamada şifresiz veri
    "MASWE-0004": (  # pakete gömülü hassas veri
        "STATIC-SECRET-*",
    ),
    "MASWE-0005": ("PRIV-LOG-001", "PRIV-LOG-002", "STATIC-AND-CODE-012"),  # log
    "MASWE-0006": ("STATIC-AND-002",),  # yedek
    "MASWE-0007": ("STATIC-AND-CODE-006", "STATIC-AND-CODE-008"),  # hatalı şifreleme
    "MASWE-0008": ("STATIC-AND-CODE-007",),  # hatalı özet
    "MASWE-0018": (  # bileşende kimlik doğrulama ya da yetki denetimi yok
        "CMP-PROV-001",
        "STATIC-AND-004",
        "STATIC-AND-004-SENSITIVE",
        "STATIC-AND-005",
        "STATIC-AND-006",
        "STATIC-AND-007",
        "STATIC-AND-008",
        "STATIC-AND-010",
    ),
    "MASWE-0026": (  # şifresiz ağ trafiği
        "NET-CLEAR-001",
        "NET-CLEAR-002",
        "STATIC-AND-003",
        "STATIC-AND-NSC-001",
        "STATIC-AND-NSC-003",
        "STATIC-IOS-001",
        "STATIC-IOS-002",
        "STATIC-IOS-003",
    ),
    "MASWE-0027": (  # sertifika doğrulaması
        "STATIC-AND-CODE-001",
        "STATIC-AND-CODE-002",
        "STATIC-AND-CODE-005",
        "STATIC-AND-NSC-002",
    ),
    "MASWE-0028": ("STATIC-AND-NSC-004-EXPIRED",),  # sertifika sabitleme
    "MASWE-0029": ("DL-REDIR-001", "STATIC-AND-015", "STATIC-AND-016", "STATIC-IOS-004"),  # deep link
    "MASWE-0032": ("STATIC-AND-CODE-013",),  # güvensiz Intent
    "MASWE-0033": ("STATIC-AND-CODE-003",),  # WebView'a açılan yerel işlev
    "MASWE-0034": ("STATIC-AND-CODE-004",),  # WebView'dan yerel dosyaya erişim
    "MASWE-0041": ("STATIC-AND-012", "STATIC-IOS-017"),  # eski işletim sistemi sürümü
    "MASWE-0042": ("STATIC-AND-011", "STATIC-IOS-016"),  # eski hedef SDK
    "MASWE-0045": ("STATIC-IOS-006", "STATIC-IOS-007", "STATIC-IOS-011"),  # derleyici korumaları
    "MASWE-0050": ("CMP-CRASH-001", "STATIC-AND-CODE-011"),  # güvenilmeyen veri
    "MASWE-0063": ("STATIC-AND-001", "STATIC-IOS-005"),  # hata ayıklama açık
    "MASWE-0066": ("STATIC-AND-014", "STATIC-IOS-009", "STATIC-IOS-010"),  # izin yönetimi
}
_BY_RULE: Final = {rule: weakness for weakness, rules in _BY_WEAKNESS.items() for rule in rules}
_SECRET_PREFIX: Final = "STATIC-SECRET-"
_NOT_SECRET: Final = frozenset({"STATIC-SECRET-FIREBASE-URL"})  # adres, sır değil


def maswe_for(rule_id: str, platform: str | None) -> str | None:
    """Kuralın MASWE numarası; karşılığı yoksa ya da platform mobil değilse (bilinmiyorsa da) None."""
    if platform not in MOBILE or rule_id in _NOT_SECRET:
        return None
    if rule_id.startswith(_SECRET_PREFIX):
        return _BY_RULE[_SECRET_PREFIX + "*"]
    return _BY_RULE.get(rule_id)


def mapped_rules() -> frozenset[str]:
    """Numarası olan kurallar (sır deseni `STATIC-SECRET-*` tek girdidir)."""
    return frozenset(_BY_RULE)
