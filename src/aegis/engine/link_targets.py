"""Deep link adresleri: intent-filter → örnek adresler + mutasyonlar — TDD-2 §9.4, ADR 0027.

Filtredeki şema × host × yol üçlülerinden somut bir **taban** kurulur:

- `valid`: filtreye uyan, geçerli görünen adres (`notes://open/1`),
- `parent`: son segmenti değiştirilebilen kök (`notes://open`): `parent/abc`, `parent/../../etc`…

Yol türü (tam / önek / desen) ipucunda ayrılmadığı için segment mutasyonu bazen filtreye uymaz; o durumda
sürücü "açacak bileşen yok" der ve fuzzer o tabanın kalan segment vakalarını atlar.

Yönlendirme denemelerindeki adres ayrılmış `.invalid` alan adındadır (RFC 2606): hiçbir zaman çözülmez,
gerçek bir siteye istek gitmez.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote

from aegis.core.hints import IntentFilterHint

REDIRECT_HOST = "aegis-redirect.invalid"
REDIRECT_URL = f"https://{REDIRECT_HOST}/aegis"
REDIRECT_PLACEHOLDER = "{redirect}"
SAMPLE_HOST = "aegis.invalid"  # filtre host belirtmiyorsa
SAMPLE_ID = "1"
VIEW = "android.intent.action.VIEW"
BROWSABLE = "android.intent.category.BROWSABLE"
# Dosya açma işleyicileri: adres değil içerik bekler, deep link değildir.
CONTENT_SCHEMES = frozenset({"content", "file"})


@dataclass(frozen=True)
class LinkBase:
    parent: str
    valid: str
    browsable: bool
    mime_type: str | None = None


def link_bases(flt: IntentFilterHint, limit: int, mime_type: str | None = None) -> list[LinkBase]:
    if VIEW not in flt.actions:
        return []
    bases: list[LinkBase] = []
    browsable = BROWSABLE in flt.categories
    for scheme in flt.schemes:
        if scheme in CONTENT_SCHEMES:
            continue
        for host in flt.hosts or ("*",):
            root = f"{scheme}://{_sample_host(host)}"
            for path in flt.paths or ("",):
                parent, valid = _sample_path(root, path)
                base = LinkBase(parent, valid, browsable, mime_type)
                if base not in bases:
                    bases.append(base)
                if len(bases) >= limit:
                    return bases
    return bases


def expand_redirect(query: str) -> tuple[str, str | None]:
    """`{redirect}` yer tutucusunu doldurur; (sorgu, beklenen dış host) döndürür."""
    if REDIRECT_PLACEHOLDER not in query:
        return query, None
    return query.replace(REDIRECT_PLACEHOLDER, quote(REDIRECT_URL, safe="")), REDIRECT_HOST


def _sample_host(host: str) -> str:
    if host in {"", "*"}:
        return SAMPLE_HOST
    return f"www{host[1:]}" if host.startswith("*.") else host


def _sample_path(root: str, path: str) -> tuple[str, str]:
    """(segment mutasyonunun kökü, filtreye uyan adres). `~` öneki: pathPattern/pathAdvancedPattern."""
    if not path:
        return root, f"{root}/{SAMPLE_ID}"
    if path.startswith("~"):
        sample = path[1:].replace("\\\\", "\\")
        sample = re.sub(r"\[[^\]]*\](?:[*+?]|\{[^}]*\})?", SAMPLE_ID, sample)
        sample = re.sub(r"(?<!\\)\.[*+]?", SAMPLE_ID, sample).replace("\\", "").replace("*", "")
        sample = sample if sample.startswith("/") else f"/{sample}"
        return root + sample.rsplit("/", 1)[0], root + sample
    tail = path if path.startswith("/") else f"/{path}"
    return root + tail.rstrip("/"), root + tail
