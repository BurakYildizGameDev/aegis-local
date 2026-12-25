"""Ağaçsız ekranın (oyun, canvas) görüntüden kurulan hâli — Faz 22a, ADR 0056.

- **Öğeler.** Görüntüde bulunan bölgeler tıklanabilir öğe olarak eklenir. Sınıfları `grid`dir: ızgara
  dokunuşu gibi koordinata gider, replay ve sürücüler için yeni bir hedef türü oluşmaz.
- **Kimlik.** Bir oyunun her hamlesi görüntüyü değiştirir. Ekran, aynı pencerede daha önce görülen ekranlarla
  bölgelerinin yerleşimine göre karşılaştırılır; yeterince benziyorsa aynı ekrandır. Ölçüldü (Puzzles): yalnız
  görüntü hash'iyle bir koşuda 81-148 "ekran" oluştu, her hamlede bütün ızgara yeniden denendi.
- **Hareketli görüntü.** Yeni görünen ekrana yeniden bakılır; yalnız yerinde duran bölgeler kullanılır.
  Ölçüldü (F-Droid): canlı kamera ekranı hep yeni sanıldı ve 10 dakikalık koşunun 2-2,5 dakikasını aldı.
- **Yön.** Cihazın boyutu koşunun başında, dik ölçülür. Oyun yatay açılınca dokunma ızgarasının alanı
  görüntüden verilir. Ölçüldü (koşu 51856277130, 5 yatay oyun): kör dokunmaların %64'ü ekranın altına
  düşüyor, sağ yarıya hiç dokunulmuyordu.
- **Değişim.** Öğeler görüntünün parmak izini taşır; dokunuşun etkisi olup olmadığı buradan anlaşılır.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from aegis.core.models import Bounds, ElementType, Locator, ScreenState, UIElement
from aegis.engine.image_hash import average_hash, hamming
from aegis.engine.strategies.coordinate_grid import TOP_MARGIN
from aegis.engine.visual_regions import find_regions

GRID_CLASS = "grid"
VISUAL_ATTRIBUTE = "visual"  # öğe görüntüden bulundu; değeri görüntünün parmak izi
SYSTEM_BAR = 0.045  # üstte durum çubuğu, altta gezinme çizgisi: bölgeleri uygulamanın değildir
SAME_LAYOUT = 0.7  # ortak bölge oranı bu değerdeyse aynı ekran
NEAR = 0.02  # iki bölgenin merkezi (uzun kenara oranla) bu kadar yakınsa aynı bölge
FEW_REGIONS = 4  # daha az bölgede yerleşim ayırt etmez: görüntü hash'i karşılaştırılır
SAME_IMAGE_BITS = 6
BLANK_RANGE = 8  # en açık ve en koyu yer arasında (0-255) bu kadar fark yoksa ekran boştur
RETAKES = 2  # yeni görünen ekrana en çok bu kadar kez daha bakılır
PATH_CELLS = 50  # bölge adının koordinat çözünürlüğü

_Point = tuple[float, float]
_Place = tuple[str, str, bool]  # uygulama, pencere, yatay mı


@dataclass(frozen=True)
class _Known:
    screen_id: str
    points: tuple[_Point, ...]
    digest: str


@dataclass(frozen=True)
class _Shot:
    regions: tuple[Bounds, ...]
    points: tuple[_Point, ...]
    digest: str
    fingerprint: str
    landscape: bool
    side: int  # dokunma koordinatında uzun kenar
    blank: bool


class VisualScreens:
    """Koşu boyunca görülen ağaçsız ekranlar. Aynı görüntü dizisi aynı kimlikleri üretir."""

    def __init__(self) -> None:
        self._known: dict[_Place, list[_Known]] = {}
        self.blank: bool | None = None  # son bakılan görüntü tek renk mi; None: görüntü okunamadı

    def apply(
        self,
        screen: ScreenState,
        image: Path,
        device_size: tuple[int, int] | None,
        retake: Callable[[], Path] | None = None,
    ) -> ScreenState:
        """Görüntü okunamazsa ekran olduğu gibi döner. `retake` ekranın görüntüsünü yeniden alır."""
        size = device_size if screen.viewport is None else None
        shot = _read(image, size)
        self.blank = None
        if shot is None:
            return screen
        place = (screen.foreground_app, screen.window_name, shot.landscape)
        screen_id = self._find(place, shot)
        moving = False
        if screen_id is None and retake is not None:
            # Yeni görünen ekran geçişin ortası ya da hareketli görüntü (kamera, oyun sahnesi) olabilir.
            for _ in range(RETAKES):
                again = _read(retake(), size)
                if again is None or again.landscape != shot.landscape:
                    break
                moving = _likeness(shot.points, shot.digest, again) < SAME_LAYOUT
                previous, shot = shot, again
                screen_id = self._find(place, shot)
                if screen_id is not None or not moving:
                    break
            if screen_id is None and moving:
                shot = _steady(previous, shot)
                screen_id = self._find(place, shot) if len(shot.points) >= FEW_REGIONS else _name(place, "")
        if screen_id is None:
            # Karşılaştırma hep ilk görülen hâlle yapılır: ekran küçük adımlarla başka bir ekrana kaymaz.
            known = self._known.setdefault(place, [])
            screen_id = _name(place, f"{len(known)}|{shot.digest}")
            known.append(_Known(screen_id, shot.points, shot.digest))
        self.blank = shot.blank
        return screen.model_copy(
            update={
                "screen_hash": screen_id,
                "abstraction_level": 0,
                "elements": (*screen.elements, *_elements(shot, screen)),
                "viewport": screen.viewport or _turned(shot, size),
            }
        )

    def _find(self, place: _Place, shot: _Shot) -> str | None:
        scored = [(_likeness(k.points, k.digest, shot), k.screen_id) for k in self._known.get(place, ())]
        best = max(scored, key=lambda s: s[0], default=(0.0, ""))
        return best[1] if best[0] >= SAME_LAYOUT else None


def is_visual(element: UIElement) -> bool:
    return VISUAL_ATTRIBUTE in element.attributes


def _read(image: Path, device_size: tuple[int, int] | None) -> _Shot | None:
    data = image.read_bytes()
    digest = average_hash(data)
    size = _size(data)
    if digest is None or size is None:
        return None
    regions: tuple[Bounds, ...] = ()
    if device_size is not None:
        # Görüntü pikseli → dokunma koordinatı (iOS'ta nokta, `wm size` değiştirilmişse ölçekli).
        regions = tuple(
            _scaled(r, max(device_size) / max(size))
            for r in find_regions(data)
            if SYSTEM_BAR * size[1] <= r.center[1] <= (1 - SYSTEM_BAR) * size[1]
        )
    side = max(device_size or size)
    points = tuple((r.center[0] / side, r.center[1] / side) for r in regions)
    return _Shot(regions, points, digest, _fingerprint(data), size[0] > size[1], side, _is_blank(data))


def _turned(shot: _Shot, device_size: tuple[int, int] | None) -> Bounds | None:
    """Ekran cihazın bildirdiği yönde değilse dokunma ızgarasının alanı; aynı yöndeyse None (bütün ekran)."""
    if device_size is None or shot.landscape == (device_size[0] > device_size[1]):
        return None
    height, width = device_size
    return Bounds(x1=0, y1=int(height * TOP_MARGIN), x2=width, y2=height)


def _steady(first: _Shot, second: _Shot) -> _Shot:
    """Hareketli görüntüde yalnız yerinde duran bölgeler: arka plan oynasa da düğmeler kalır."""
    kept = [i for i, p in enumerate(second.points) if _has_near(p, first.points)]
    return replace(
        second,
        regions=tuple(second.regions[i] for i in kept),
        points=tuple(second.points[i] for i in kept),
    )


def _name(place: _Place, detail: str) -> str:
    return f"img:{hashlib.sha1(f'{place}|{detail}'.encode()).hexdigest()[:16]}"


def _likeness(points: tuple[_Point, ...], digest: str, shot: _Shot) -> float:
    if min(len(points), len(shot.points)) < FEW_REGIONS:
        few = max(len(points), len(shot.points)) < 2 * FEW_REGIONS
        return 1.0 if few and hamming(digest, shot.digest) <= SAME_IMAGE_BITS else 0.0
    shared = sum(_has_near(p, shot.points) for p in points) + sum(_has_near(p, points) for p in shot.points)
    return shared / (len(points) + len(shot.points))


def _has_near(point: _Point, others: tuple[_Point, ...]) -> bool:
    return any(abs(point[0] - x) <= NEAR and abs(point[1] - y) <= NEAR for x, y in others)


def _elements(shot: _Shot, screen: ScreenState) -> list[UIElement]:
    """Ağacın zaten verdiği düğmenin üstündeki bölge eklenmez."""
    known = [e.bounds for e in screen.elements if e.clickable or e.editable or e.checkable]
    known = [
        b for b in known if b.area <= 0.2 * shot.side * shot.side
    ]  # bütün ekranı kaplayan tuval sayılmaz
    out: list[UIElement] = []
    seen: set[str] = set()
    for region, point in zip(shot.regions, shot.points, strict=True):
        x, y = region.center
        path = f"region/{round(point[0] * PATH_CELLS)}/{round(point[1] * PATH_CELLS)}"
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
                attributes={VISUAL_ATTRIBUTE: shot.fingerprint},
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


def _is_blank(data: bytes) -> bool:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        bar = round(img.height * SYSTEM_BAR)
        body = img.convert("RGB").crop((0, bar, img.width, img.height - bar))
        ranges = body.resize((128, 128), Image.Resampling.BOX).getextrema()
    return all(isinstance(r, tuple) and r[1] - r[0] <= BLANK_RANGE for r in ranges)


def _fingerprint(data: bytes) -> str:
    """Durum çubuğu (saat, pil) dışındaki görüntünün özeti; küçük parlaklık gürültüsünü yok sayar."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        body = img.convert("L").crop((0, round(img.height * SYSTEM_BAR), img.width, img.height))
        small = body.resize((64, 64), Image.Resampling.BOX).tobytes()
    return hashlib.sha1(bytes(v // 8 for v in small)).hexdigest()[:12]
