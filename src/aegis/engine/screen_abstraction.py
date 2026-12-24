"""Ekran soyutlama — TDD-1 §7.1, TDD-2 §10.

"İki ekran aynı mı?" sorusunun cevabı keşfin kalitesini belirler. Sürücü ham `ScreenState` verir;
motor burada platformdan bağımsız bir `screen_hash` üretir:

| Seviye | Hash'e giren |
|---|---|
| L0 | ön plan uygulaması + pencere adı |
| L1 | L0 + etkileşimli öğelerin (sınıf, kimlik) çoklu kümesi (tekrar 3'te kesilir) |
| L2 | L1 + statik metinler (normalize; kullanıcı girdisi ve liste içeriği hariç) |
| L3 | L2 + işaretli/etkin durumları |

`auto` modunda her ekran L1 ile başlar. Bir L1 hash'inin altında `refine_threshold`'dan fazla farklı
L2 görülürse (ör. tek pencereli, bildirimsel UI'lı uygulama) o L1 için kalıcı olarak L2'ye geçilir. Karar
`screen_observed.data.abstraction_level` alanına yazılır; replay aynı kararı oradan okur.

Ağaçsız ekranlarda (canvas/oyun) yapısal hash anlamsızdır: sürücünün verdiği hash korunur (seviye 0)
ya da motor ekran görüntüsünün algısal hash'ini kullanır (`image_hash.py`).
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Literal

from aegis.core.models import ScreenState, UIElement

LIST_CAP = 3  # aynı (sınıf, kimlik) öğesinden en fazla bu kadarı sayılır (liste uzunluğu hash'e girmez)
TEXT_CAP = 40  # normalize metin bu uzunlukta kesilir
OBSERVED_TEXTS_MAX = 40  # screen_observed.texts için üst sınır
OBSERVED_TEXT_LEN = 200

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_DATETIME = re.compile(
    r"\b\d{4}-\d{1,2}-\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?\b"
    r"|\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b"
    r"|\b\d{1,2}:\d{2}(?::\d{2})?(?:\s?[AaPp][Mm])?\b"
)
_TOKEN = re.compile(r"\b[A-Za-z0-9+/_=-]{24,}\b")
_DIGITS = re.compile(r"\d+")
_SPACE = re.compile(r"\s+")


def normalize_text(text: str, canaries: Iterable[str] = ()) -> str:
    """L2+ metin maskeleme: canary → `<canary>`, e-posta → `<email>`, tarih/saat → `<dt>`,
    24+ karakterlik token → `<tok>`, rakam dizisi → `#`. Boşluklar sadeleşir, sonuç kesilir."""
    out = text
    for canary in sorted((c for c in canaries if c), key=len, reverse=True):
        out = out.replace(canary, "<canary>")
    out = _EMAIL.sub("<email>", out)
    out = _DATETIME.sub("<dt>", out)
    out = _TOKEN.sub(lambda m: "<tok>" if any(ch.isdigit() for ch in m.group()) else m.group(), out)
    out = _DIGITS.sub("#", out)
    return _SPACE.sub(" ", out).strip()[:TEXT_CAP]


def _own(screen: ScreenState) -> list[UIElement]:
    """Ön plandaki uygulamanın öğeleri (sürücü ek paket bilgisi verdiyse ona göre süzülür)."""
    return [
        e
        for e in screen.elements
        if e.attributes.get("package", screen.foreground_app) == screen.foreground_app
    ]


def _interactive(e: UIElement) -> bool:
    return e.clickable or e.long_clickable or e.editable or e.scrollable or e.checkable


def _key(e: UIElement) -> tuple[str, str]:
    return (e.locator.class_name, e.locator.resource_id or "")


def _in_scrollable(elements: Sequence[UIElement]) -> set[str]:
    """Kaydırılabilir bir kabın ALTINDAKİ öğelerin yolları (liste içeriği: dinamik)."""
    roots = [e.locator.structural_path + "/" for e in elements if e.scrollable]
    return {
        e.locator.structural_path
        for e in elements
        if any(e.locator.structural_path.startswith(r) for r in roots)
    }


def _l1_parts(elements: Sequence[UIElement]) -> list[str]:
    counts = Counter(_key(e) for e in elements if _interactive(e))
    return sorted(f"{cls}#{rid}x{min(n, LIST_CAP)}" for (cls, rid), n in counts.items())


def _static_elements(elements: Sequence[UIElement]) -> list[UIElement]:
    """L2'ye metni girecek öğeler: düzenlenemez, liste içeriği değil, tekrarlanan kimlikli değil."""
    dynamic = _in_scrollable(elements)
    counts = Counter(_key(e) for e in elements)
    return [
        e
        for e in elements
        if not e.editable
        and not e.password
        and e.locator.structural_path not in dynamic
        and not (e.locator.resource_id and counts[_key(e)] > 1)
    ]


def level_parts(screen: ScreenState, level: int, canaries: Iterable[str] = ()) -> list[str]:
    elements = _own(screen)
    parts = [screen.foreground_app, screen.window_name]
    if level >= 1:
        parts += _l1_parts(elements)
    if level >= 2:
        canary_list = tuple(canaries)
        texts = set()
        for e in _static_elements(elements):
            for raw in (e.text, e.content_desc):
                norm = normalize_text(raw, canary_list) if raw else ""
                if norm:
                    texts.add(norm)
        parts += [f"t:{t}" for t in sorted(texts)]
    if level >= 3:
        states = Counter(
            f"{cls}#{rid}:{int(e.checked)}{int(e.enabled)}"
            for e in _static_elements(elements)
            if _interactive(e) or e.checkable
            for cls, rid in (_key(e),)
        )
        parts += [f"st:{k}x{min(n, LIST_CAP)}" for k, n in sorted(states.items())]
    return parts


def level_hash(screen: ScreenState, level: int, canaries: Iterable[str] = ()) -> str:
    digest = hashlib.sha1("|".join(level_parts(screen, level, canaries)).encode("utf-8")).hexdigest()[:10]
    return f"s{level}:{digest}"


def content_digest(screen: ScreenState) -> str:
    """Ekranın TAM içeriği (metinler, girdiler, durumlar; sınırlar hariç): "aksiyon etki etti mi?"."""
    parts = [screen.foreground_app, screen.window_name, str(screen.tree_available)]
    parts += sorted(
        f"{e.locator.class_name}#{e.locator.resource_id or ''}#{e.locator.structural_path}"
        f"#{e.text}#{e.content_desc}#{int(e.checked)}{int(e.enabled)}{int(e.focused)}"
        f"{e.attributes.get('visual', '')}"  # görüntüden bulunan bölge: görüntünün parmak izi
        for e in screen.elements
    )
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()[:12]


def observed_texts(screen: ScreenState) -> list[str]:
    """`screen_observed.texts`: ekranda görünen düzenlenemez metinler (oracle'lar için; ör. hata
    diyaloğu). Kullanıcı girdisi ve parola alanları yazılmaz."""
    seen: dict[str, None] = {}
    for e in screen.elements:
        if e.editable or e.password:
            continue
        for raw in (e.text, e.content_desc):
            text = _SPACE.sub(" ", raw).strip()[:OBSERVED_TEXT_LEN]
            if text:
                seen.setdefault(text, None)
        if len(seen) >= OBSERVED_TEXTS_MAX:
            break
    return list(seen)[:OBSERVED_TEXTS_MAX]


class ScreenAbstraction:
    """Sabit seviye ya da `auto` (L1 → gerektiğinde L2) ekran kimliği üretir."""

    def __init__(self, level: int | Literal["auto"] = "auto", refine_threshold: int = 4) -> None:
        self.level = level
        self.refine_threshold = refine_threshold
        self._variants: dict[str, set[str]] = {}
        self.refined: set[str] = set()  # L2'ye inceltilmiş L1 hash'leri

    def identify(self, screen: ScreenState, canaries: Iterable[str] = ()) -> tuple[str, int]:
        """(hash, seviye). Ağaçsız ekranda sürücünün hash'i korunur (seviye 0 değil: sürücününki)."""
        if not screen.tree_available:
            return screen.screen_hash, screen.abstraction_level
        canary_list = tuple(canaries)
        if self.level != "auto":
            return level_hash(screen, self.level, canary_list), self.level
        l1 = level_hash(screen, 1, canary_list)
        l2 = level_hash(screen, 2, canary_list)
        if l1 in self.refined:
            return l2, 2
        variants = self._variants.setdefault(l1, set())
        variants.add(l2)
        if len(variants) > self.refine_threshold:
            self.refined.add(l1)
            return l2, 2
        return l1, 1

    def apply(self, screen: ScreenState, canaries: Iterable[str] = ()) -> ScreenState:
        screen_hash, level = self.identify(screen, canaries)
        if screen_hash == screen.screen_hash and level == screen.abstraction_level:
            return screen
        return screen.model_copy(update={"screen_hash": screen_hash, "abstraction_level": level})
