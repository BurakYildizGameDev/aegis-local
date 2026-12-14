"""Yanıt karşılaştırma — TDD-1 §14.5, ADR 0008.

Kesin kanıt canary'dir: araç onu A'nın hesabına yazdı, başkasının yanıtında görünmemeli. Canary yoksa
JSON'un alanları ve değerleri karşılaştırılır. Zaman damgası ve kimlik alanlarının yalnızca varlığına bakılır:
değerleri istekten isteğe değişebilir ya da zaten istekte yazılıdır.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from aegis.core.canary import CANARY_RE
from aegis.network.masking import decode_text, is_binary, parse_json

_VOLATILE_KEY = re.compile(
    r"(?:^|_)(?:id|uuid|guid|ts|time|timestamp|date|datetime|created|updated|modified|expires|at|nonce|etag"
    r"|request_id|trace_id)$"
)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_WORD = re.compile(r"\w+")


def canaries(text: str) -> set[str]:
    return set(CANARY_RE.findall(text))


def body_canaries(body: bytes, content_type: str = "") -> set[str]:
    """JSON kaçışları canary'yi ham metinde gizleyebilir: ayrıştırılmış değerlere de bakılır."""
    found = canaries(decode_text(body, content_type))
    data = parse_json(body, content_type)
    if data is not None:
        for _, value in _leaves(data, ""):
            found |= canaries(value) if isinstance(value, str) else set()
    return found


def similarity(
    reference: bytes, other: bytes, reference_type: str = "", other_type: str = ""
) -> float | None:
    """0–1; yanıtlar ayırt edici veri taşımıyorsa (boş liste, yalnızca kimlik/zaman) None."""
    if not reference or is_binary(reference, reference_type):
        # İkili gövdede (resim, PDF) benzerlik ölçülemez, yalnızca birebir aynılık.
        return None if not reference else float(reference == other)
    left, right = parse_json(reference, reference_type), parse_json(other, other_type)
    if left is None and right is None:
        return _jaccard(_words(reference, reference_type), _words(other, other_type))
    if left is None or right is None:
        return 0.0
    facts, told = _facts(left)
    if not told:
        return None
    return _jaccard(facts, _facts(right)[0])


def _facts(data: Any) -> tuple[set[str], bool]:
    """(alan ve değerler kümesi, ayırt edici bir değer var mı)."""
    facts: set[str] = set()
    told = False
    for path, value in _leaves(data, ""):
        facts.add(path)
        key = path.rsplit(".", 1)[-1].removesuffix("[]")
        if _volatile(key, value):
            continue
        facts.add(f"{path}={value!r}")
        told = told or (value not in (None, "", 0) and not isinstance(value, bool))
    return facts, told


def _volatile(key: str, value: Any) -> bool:
    name = _CAMEL.sub("_", key).replace("-", "_").lower()
    return bool(_VOLATILE_KEY.search(name)) or (isinstance(value, str) and bool(_TIMESTAMP.match(value)))


def _leaves(node: Any, path: str) -> Iterator[tuple[str, Any]]:
    """Dizinin sırası önemsizdir: öğeler aynı yolu paylaşır."""
    if isinstance(node, dict) and node:
        for key, value in node.items():
            yield from _leaves(value, f"{path}.{key}")
    elif isinstance(node, list) and node:
        for value in node:
            yield from _leaves(value, f"{path}[]")
    else:
        yield path, None if isinstance(node, dict | list) else node


def _words(body: bytes, content_type: str) -> set[str]:
    return set(_WORD.findall(decode_text(body, content_type)))


def _jaccard(left: set[str], right: set[str]) -> float | None:
    if not left:
        return None
    return len(left & right) / len(left | right)
