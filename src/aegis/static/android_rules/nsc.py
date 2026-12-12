"""Ağ güvenlik yapılandırması (NSC) kuralları — TDD-2 §8.2 `STATIC-AND-NSC-001` … `004`.

`base-config`, `domain-config` (iç içe olabilir) ve `debug-overrides` ayrı değerlendirilir:
`debug-overrides` yalnızca debuggable derlemelerde etkindir, bu yüzden oradaki kullanıcı CA güveni bulgu
değildir.
"""

from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from typing import Any

from aegis.core.findings import Confidence
from aegis.core.hints import StaticFinding, StaticLocation
from aegis.static.android_rules.manifest import excerpt, flag
from aegis.static.base import finding


def _domains(cfg: ET.Element) -> list[str]:
    out = []
    for d in cfg.findall("domain"):
        name = (d.text or "").strip()
        if name:
            sub = d.get("includeSubdomains", "").lower() == "true"
            out.append(f"*.{name}" if sub else name)
    return out


def _domain_configs(el: ET.Element) -> Iterator[ET.Element]:
    for cfg in el.findall("domain-config"):
        yield cfg
        yield from _domain_configs(cfg)


def _user_ca(cfg: ET.Element) -> bool:
    anchors = cfg.find("trust-anchors")
    return anchors is not None and any(c.get("src") == "user" for c in anchors.findall("certificates"))


def evaluate(root: ET.Element, file: str, today: dt.date) -> tuple[list[StaticFinding], dict[str, Any]]:
    out: list[StaticFinding] = []
    base = root.find("base-config")
    configs = list(_domain_configs(root))
    summary: dict[str, Any] = {
        "file": file,
        "base_cleartext": bool(base is not None and flag(base, "cleartextTrafficPermitted")),
        "cleartext_domains": [],
        "user_ca": [],
        "pinned_domains": [],
        "debug_overrides": root.find("debug-overrides") is not None,
    }
    if base is not None and flag(base, "cleartextTrafficPermitted"):
        out.append(
            finding(
                "STATIC-AND-NSC-001",
                "NSC: tüm alan adlarında şifresiz HTTP'ye izin var",
                '`<base-config cleartextTrafficPermitted="true">`: uygulama her sunucuyla HTTP üzerinden '
                "konuşabilir.",
                StaticLocation(file=file, element="base-config", excerpt=excerpt(base)),
                cwe="CWE-319",
                masvs="MASVS-NETWORK-1",
            )
        )
    for label, cfg in [
        ("base-config", base),
        *[("domain-config " + ",".join(_domains(c)), c) for c in configs],
    ]:
        if cfg is not None and _user_ca(cfg):
            summary["user_ca"].append(label)
            out.append(
                finding(
                    "STATIC-AND-NSC-002",
                    "NSC: kullanıcı tarafından yüklenen CA'lara güveniliyor",
                    f'`{label}` içinde `<certificates src="user"/>` (debug-overrides dışında): cihaza '
                    "kullanıcının yüklediği bir sertifikayla TLS trafiği okunabilir/değiştirilebilir.",
                    StaticLocation(file=file, element=label, excerpt=excerpt(cfg)),
                    cwe="CWE-295",
                    masvs="MASVS-NETWORK-1",
                )
            )
    cleartext = sorted({d for c in configs if flag(c, "cleartextTrafficPermitted") for d in _domains(c)})
    summary["cleartext_domains"] = cleartext
    if cleartext:
        out.append(
            finding(
                "STATIC-AND-NSC-003",
                f"NSC: {len(cleartext)} alan adında şifresiz HTTP izni",
                "Şu alan adlarına HTTP ile bağlanılabiliyor: " + ", ".join(cleartext),
                StaticLocation(file=file, element="domain-config", excerpt=", ".join(cleartext)[:300]),
                key="cleartext-domains",
                cwe="CWE-319",
                masvs="MASVS-NETWORK-1",
            )
        )
    for cfg in configs:
        pins = cfg.find("pin-set")
        if pins is None:
            continue
        domains = _domains(cfg)
        summary["pinned_domains"] += domains
        expiration = pins.get("expiration")
        expired = False
        if expiration:
            try:
                expired = dt.date.fromisoformat(expiration) < today
            except ValueError:
                expired = False
        loc = StaticLocation(file=file, element="pin-set " + ",".join(domains), excerpt=excerpt(pins))
        if expired:
            out.append(
                finding(
                    "STATIC-AND-NSC-004-EXPIRED",
                    f"NSC: sertifika sabitlemenin süresi dolmuş ({expiration})",
                    f'`{", ".join(domains)}` için pin-set `expiration="{expiration}"` geçmişte: Android '
                    "süresi dolan sabitlemeyi uygulamaz, yani bu alan adlarında sabitleme yok.",
                    loc,
                    cwe="CWE-295",
                    masvs="MASVS-NETWORK-2",
                )
            )
        else:
            out.append(
                finding(
                    "STATIC-AND-NSC-004",
                    f"NSC: sertifika sabitleme var ({', '.join(domains)})",
                    "Bilgi (olumlu): bu alan adlarında sertifika sabitleme tanımlı. Dinamik ağ yakalama bu "
                    "alan adlarında başarısız olabilir.",
                    loc,
                    confidence=Confidence.CONFIRMED,
                    masvs="MASVS-NETWORK-2",
                )
            )
    return out, summary
