"""Sistemin dosya seçicisinden geçme — ADR 0054.

"Yeni kasa", "Dışa aktar", "Dosya ekle" gibi düğmeler Android'in belge seçicisini (DocumentsUI) açar. Seçici
başka bir uygulamadır; araç yalnızca geri dönünce o düğmelerin arkasındaki ekranlar hiç görülmüyordu.

`step()` saf fonksiyondur: seçicinin ekranından bir sonraki dokunuşu bulur. Öğe kimlikleri Android 11, 14 ve
16'nın gerçek ekranlarından alındı (`tests/fixtures/android/ui_picker_*.xml`):

- `button1`: "Kaydet", "Bu klasörü kullan" ve onay pencerelerinin olumlu düğmesi. Etkinse seçim hazırdır.
- Etkin olmayan `button1`: klasör seçimi, bu klasör verilemez. Bir alt klasöre girilir.
- Liste boşsa menüden "İndirilenler"e geçilir (ADR 0071).
- `button1` yok: dosya açma. Listedeki seçilebilir dosyalar sırayla seçilir. Dosyayı klasörden ve
  "diğer uygulamalar" satırından adının altındaki boyut ayırır
  (ızgarada `details`, listede `metadata`, Android 11'in listesinde `size`).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from aegis.core.models import UIElement

DOCUMENTS = frozenset({"com.android.documentsui", "com.google.android.documentsui"})
# Android 13'ten beri fotoğraf ve video için ayrı bir seçici var; Android 16'da ayrı bir uygulama (ADR 0079).
PHOTOS = frozenset(
    {
        "com.android.providers.media.module",
        "com.google.android.providers.media.module",
        "com.android.photopicker",
        "com.google.android.photopicker",
    }
)
PACKAGES = DOCUMENTS | PHOTOS
MAX_STEPS = 8  # boş listeden "İndirilenler"e geçiş (2 bekleme, 2 dokunma), bekleme, 2 kaydırma, seçim
MAX_WAITS = 2
MAX_SCROLLS = 2
MAX_COMPLETED = 20  # koşu başına; cihazda sınırsız dosya birikmesin
MAX_FRUITLESS = 2  # "İndirilenler"de de uygun dosya çıkmayan açılış; sonra menüye girilmez
_DOWNLOADS = frozenset({"downloads", "download", "indirilenler", "i̇ndirilenler"})
_SIZE = re.compile(r"\d\s?[kKMGT]?B\b")
# Android 11'den beri bir uygulamaya verilemeyen klasörler
_RESERVED_FOLDERS = frozenset({"android", "download", "downloads"})


@dataclass
class PickerState:
    """Seçicinin bir açılışı boyunca ve açılışlar arasında tutulan bilgi."""

    steps: int = 0
    waits: int = 0
    cancelling: bool = False
    cancel_next: bool = False  # son sonuç seçimdi: sıradaki açılış bilerek iptal edilir
    completed: int = 0
    route: str = ""  # "" → "menu" (kökler menüsü açıldı) → "downloads" (İndirilenler'e girildi)
    scrolls: int = 0
    fruitless: int = 0

    def closed(self) -> None:
        self.steps = self.waits = self.scrolls = 0
        self.route = ""
        self.cancelling = False


@dataclass(frozen=True)
class PickerStep:
    choice: str  # "confirm" | "file" | "folder" | "menu" | "downloads" | "scroll" | "wait" | "cancel"
    target: UIElement | None = None  # None: "wait" bekler, "scroll" listeyi kaydırır, "cancel" BACK


def decide_picker(elements: Sequence[UIElement], state: PickerState, allowed: bool) -> PickerStep:
    """Açılışlar sırayla tamamlanır ve iptal edilir: uygulamanın iptali karşılaması da denenmiş olur.

    Sıra yalnız gerçekleşen seçimle değişir. Ölçüldü (KeePassDX): boş listeli "kasa aç" tamamlama sırasını
    harcıyor, ardından gelen "yeni kasa" dört açılışın dördünde de iptale düşüyor, kasa hiç oluşmuyordu.

    `allowed` False ise (fiziksel cihaz) her zaman iptal: kullanıcının dosyası uygulamaya verilmez."""
    if state.steps == 0:
        full = state.completed >= MAX_COMPLETED
        state.cancelling = not allowed or full or state.cancel_next
        state.cancel_next = False
    state.steps += 1
    if state.cancelling or state.steps > MAX_STEPS:
        state.cancelling = True
        return PickerStep("cancel")
    if state.route == "menu" and (downloads := _downloads_root(elements)):
        state.route = "downloads"
        state.waits = MAX_WAITS - 1
        return PickerStep("downloads", downloads)
    found = step(elements, state.completed)
    if found is None:
        if state.waits < MAX_WAITS:  # liste henüz yüklenmemiş olabilir
            state.waits += 1
            return PickerStep("wait")
        if state.route == "" and state.fruitless < MAX_FRUITLESS and (menu := _roots_button(elements)):
            state.route = "menu"
            state.waits = MAX_WAITS - 1  # menü kayarak açılır: bir bekleme hakkı
            return PickerStep("menu", menu)
        if state.route == "downloads" and state.scrolls < MAX_SCROLLS:
            # Ölçüldü (Pitcher, AnDraw): yatayda uygun dosya listenin görünmeyen kısmında kalıyor.
            state.scrolls += 1
            return PickerStep("scroll")
        if state.route:
            state.fruitless += 1
        state.cancelling = True
        return PickerStep("cancel")
    if found.choice in {"confirm", "file"}:
        state.fruitless = 0
        state.completed += 1
        state.cancel_next = True
    return found


def step(elements: Sequence[UIElement], turn: int = 0) -> PickerStep | None:
    """`turn`: listede birden çok dosya varsa her seçimde sıradaki alınır (ADR 0071)."""
    photos = [e for e in elements if str(e.attributes.get("package", "")) in PHOTOS]
    if photos:
        return _photo_step(photos, turn)
    own = [e for e in elements if str(e.attributes.get("package", "")) in DOCUMENTS]
    confirm = next((e for e in own if _id(e) == "button1"), None)
    if confirm is not None and confirm.enabled:
        return PickerStep("confirm", confirm)
    naming = any(e.editable and _id(e) == "title" for e in own)
    if confirm is not None and naming:
        return None  # adı boş dosya kaydedilemez
    entries = _entries(own)
    # Uygulamanın istemediği türdeki dosya soluk (kapalı) durur, dokunmak bir şey yapmaz.
    files = [title for title, is_file in entries if is_file and title.enabled]
    if confirm is None and files:
        return PickerStep("file", files[turn % len(files)])
    for title, is_file in entries:
        if confirm is not None and not is_file and title.text.casefold() not in _RESERVED_FOLDERS:
            return PickerStep("folder", title)
    return None


def _photo_step(own: Sequence[UIElement], turn: int) -> PickerStep | None:
    """Tek seçimde fotoğrafa dokunmak yeter; çoklu seçimde ardından "Ekle" (`button_add`) çıkar. Fotoğrafı
    "Albümler" sekmesinden ve düğmelerden uzun basılabilmesi ayırır (açıklaması cihazın dilinde).

    Android 16'da kimlik yok: seçilince listenin ardından alt çubuk gelir, son düğmesi "Bitti"dir."""
    add = next((e for e in own if _id(e) == "button_add" and e.enabled), None)
    if add is not None:
        return PickerStep("confirm", add)
    tiles = [e for e in own if e.clickable and e.long_clickable and e.enabled and not _id(e)]
    if tiles and str(tiles[-1].attributes.get("package", "")).endswith(".photopicker"):
        bar = [e for e in own[own.index(tiles[-1]) + 1 :] if e.clickable and e.enabled]
        if bar:
            return PickerStep("confirm", bar[-1])
    return PickerStep("file", tiles[turn % len(tiles)]) if tiles else None


def _entries(own: Sequence[UIElement]) -> list[tuple[UIElement, bool]]:
    """Listedeki (ad, dosya mı) çiftleri: boyut satırı kendi adından sonra, sonraki addan önce gelir."""
    out: list[tuple[UIElement, bool]] = []
    for element in own:
        short = _id(element)
        if short == "title" and not element.editable and element.text:
            out.append((element, False))
        elif short in {"details", "metadata", "size"} and out and _SIZE.search(element.text):
            out[-1] = (out[-1][0], True)
    return out


def _id(element: UIElement) -> str:
    return (element.locator.resource_id or "").rsplit("/", 1)[-1]


def _roots_button(elements: Sequence[UIElement]) -> UIElement | None:
    """Boş "Son dosyalar" listesinin sol üstündeki menü düğmesi. Ölçüldü (Android 11, 14, 16): ses
    dosyaları bu listede hiç çıkmıyor, "İndirilenler"de çıkıyor (ADR 0071). Kaydetme ve klasör
    ekranında kullanılmaz."""
    own = [e for e in elements if str(e.attributes.get("package", "")) in DOCUMENTS]
    if any(_id(e) == "button1" for e in own):
        return None
    buttons = [e for e in own if e.clickable and not _id(e) and e.locator.class_name.endswith("ImageButton")]
    return min(buttons, key=lambda e: (e.bounds.y1, e.bounds.x1), default=None)


def _downloads_root(elements: Sequence[UIElement]) -> UIElement | None:
    own = (e for e in elements if str(e.attributes.get("package", "")) in PACKAGES)
    return next((e for e in own if _id(e) == "title" and e.text.casefold() in _DOWNLOADS), None)
