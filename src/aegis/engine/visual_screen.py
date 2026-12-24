"""Ağaçsız ekranın (oyun, canvas) görüntüden kurulan hâli — Faz 22a, ADR 0056.

- **Öğeler.** Görüntüde bulunan bölgeler tıklanabilir öğe olarak eklenir. Sınıfları `grid`dir: ızgara
  dokunuşu gibi koordinata gider, replay ve sürücüler için yeni bir hedef türü oluşmaz.
- **Kimlik.** Bir oyunun her hamlesi görüntüyü değiştirir. Ekran, aynı pencerede daha önce görülen ekranlarla
  bölgelerinin yerleşimine göre karşılaştırılır; yeterince benziyorsa aynı ekrandır. Ölçüldü (Puzzles): yalnız
  görüntü hash'iyle bir koşuda 81-148 "ekran" oluştu, her hamlede bütün ızgara yeniden denendi.
- **Değişim.** Öğeler görüntünün parmak izini taşır; dokunuşun etkisi olup olmadığı buradan anlaşılır.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

from aegis.core.models import Bounds, ElementType, Locator, ScreenState, UIElement
from aegis.engine.image_hash import average_hash, hamming
from aegis.engine.visual_regions import find_regions

GRID_CLASS = "grid"
VISUAL_ATTRIBUTE = "visual"  # öğe görüntüden bulundu; değeri görüntünün parmak izi
SYSTEM_BAR = 0.045  # üstte durum çubuğu, altta gezinme çizgisi: bölgeleri uygulamanın değildir
SAME_LAYOUT = 0.7  # ortak bölge oranı bu değerdeyse aynı ekran
NEAR = 0.02  # iki bölgenin merkezi (uzun kenara oranla) bu kadar yakınsa aynı bölge
FEW_REGIONS = 4  # daha az bölgede yerleşim ayırt etmez: görüntü hash'i karşılaştırılır
SAME_IMAGE_BITS = 6
PATH_CELLS = 50  # bölge adının koordinat çözünürlüğü

_Point = tuple[float, float]


@dataclass(frozen=True)
class _Known:
    screen_id: str
    points: tuple[_Point, ...]
    digest: str


class VisualScreens:
    """Koşu boyunca görülen ağaçsız ekranlar. Aynı görüntü dizisi aynı kimlikleri üretir."""

    def __init__(self) -> None:
        self._known: dict[tuple[str, str, bool], list[_Known]] = {}

    def apply(self, screen: ScreenState, image: Path, device_size: tuple[int, int] | None) -> ScreenState:
        """Görüntü okunamazsa ekran olduğu gibi döner."""
        data = image.read_bytes()
        digest = average_hash(data)
        size = _size(data)
        if digest is None or size is None:
            return screen
        regions: list[Bounds] = []
        if screen.viewport is None and device_size is not None:
            # Görüntü pikseli → dokunma koordinatı (iOS'ta nokta, `wm size` değiştirilmişse ölçekli).
            regions = [
                _scaled(r, max(device_size) / max(size))
                for r in find_regions(data)
                if SYSTEM_BAR * size[1] <= r.center[1] <= (1 - SYSTEM_BAR) * size[1]
            ]
        long_side = max(device_size) if device_size is not None else max(size)
        points = tuple((r.center[0] / long_side, r.center[1] / long_side) for r in regions)
        place = (screen.foreground_app, screen.window_name, size[0] > size[1])
        update = {
            "screen_hash": self._identify(place, points, digest),
            "abstraction_level": 0,
            "elements": (*screen.elements, *_elements(regions, screen, long_side, _fingerprint(data))),
        }
        return screen.model_copy(update=update)

    def _identify(self, place: tuple[str, str, bool], points: tuple[_Point, ...], digest: str) -> str:
        known = self._known.setdefault(place, [])
        best = max(known, key=lambda k: _likeness(k, points, digest), default=None)
        if best is not None and _likeness(best, points, digest) >= SAME_LAYOUT:
            return best.screen_id
        # Karşılaştırma hep ilk görülen hâlle yapılır: ekran küçük adımlarla başka bir ekrana kaymaz.
        name = f"{place}|{len(known)}|{digest}"
        screen_id = f"img:{hashlib.sha1(name.encode()).hexdigest()[:16]}"
        known.append(_Known(screen_id, points, digest))
        return screen_id


def is_visual(element: UIElement) -> bool:
    return VISUAL_ATTRIBUTE in element.attributes


def _likeness(known: _Known, points: tuple[_Point, ...], digest: str) -> float:
    if min(len(known.points), len(points)) < FEW_REGIONS:
        few = max(len(known.points), len(points)) < 2 * FEW_REGIONS
        return 1.0 if few and hamming(known.digest, digest) <= SAME_IMAGE_BITS else 0.0
    shared = sum(_has_near(p, points) for p in known.points) + sum(_has_near(p, known.points) for p in points)
    return shared / (len(known.points) + len(points))


def _has_near(point: _Point, others: tuple[_Point, ...]) -> bool:
    return any(abs(point[0] - x) <= NEAR and abs(point[1] - y) <= NEAR for x, y in others)


def _elements(
    regions: list[Bounds], screen: ScreenState, long_side: int, fingerprint: str
) -> list[UIElement]:
    """Ağacın zaten verdiği düğmenin üstündeki bölge eklenmez."""
    known = [e.bounds for e in screen.elements if e.clickable or e.editable or e.checkable]
    known = [b for b in known if b.area <= 0.2 * long_side * long_side]
    out: list[UIElement] = []
    seen: set[str] = set()
    for region in regions:
        x, y = region.center
        path = f"region/{round(x / long_side * PATH_CELLS)}/{round(y / long_side * PATH_CELLS)}"
        if path in seen or any(b.x1 <= x <= b.x2 and b.y1 <= y <= b.y2 for b in known):
            continue
        seen.add(path)
        out.append(
            UIElement(
                element_id=path,
                element_type=ElementType.UNKNOWN,
                bounds=region,
                clickable=True,
                locator=Locator(class_name=GRID_CLASS, structural_path=path, bounds=region),
                attributes={VISUAL_ATTRIBUTE: fingerprint},
            )
        )
    return out


def _scaled(bounds: Bounds, ratio: float) -> Bounds:
    if ratio == 1:
        return bounds
    return Bounds(
        x1=round(bounds.x1 * ratio),
        y1=round(bounds.y1 * ratio),
        x2=round(bounds.x2 * ratio),
        y2=round(bounds.y2 * ratio),
    )


def _size(data: bytes) -> tuple[int, int] | None:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as img:
            return img.width, img.height
    except Exception:
        return None


def _fingerprint(data: bytes) -> str:
    """Durum çubuğu (saat, pil) dışındaki görüntünün özeti; küçük parlaklık gürültüsünü yok sayar."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        body = img.convert("L").crop((0, round(img.height * SYSTEM_BAR), img.width, img.height))
        small = body.resize((64, 64), Image.Resampling.BOX).tobytes()
    return hashlib.sha1(bytes(v // 8 for v in small)).hexdigest()[:12]
