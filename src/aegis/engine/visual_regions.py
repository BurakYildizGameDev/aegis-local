"""Ekran görüntüsünden dokunulabilir bölgeler — Faz 22a, ADR 0056.

Oyunlar ve özel çizimler düğmelerini sisteme bildirmez. Düğme, menü yazısı ve oyun taşı çoğunlukla çevresinden
bir kenarla ayrılır; bölgeler bu kenarlardan bulunur:

1. Görüntü küçültülür (uzun kenar `LONG_SIDE`), renk kanallarının kenarları çıkarılır.
2. **Yüzey:** kenarlarla çevrili, dikdörtgene yakın düz alan (düğme yüzü, tahta karesi).
3. **Şekil:** bitişik kenar kümesi (çerçevesiz yazı, simge). Tek şekil taşıyan yüzey düğmedir ve şeklin yerini
   alır; birden çok şekil taşıyan yüzey paneldir (açılır menü) ve yerini şekillere bırakır.

Bulunan bölge düğme olmayabilir: sonuç yalnız dokunma sırasını belirler, bulgu üretmez. Pillow dışında
bağımlılık yoktur; görüntü açılamazsa boş liste döner.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from pathlib import Path

from aegis.core.models import Bounds

LONG_SIDE = 320
EDGE_LEVEL = 40  # kenar sayılan parlaklık farkı (0-255)
MIN_SIDE = 0.018  # uzun kenara oranla en küçük bölge kenarı (2400 pikselde 43)
MIN_FACE = 0.0012  # ekran alanına oranla en küçük ve en büyük yüzey
MAX_AREA = 0.2
MIN_FILL = 0.6  # yüzeyin kendi çerçevesini doldurma oranı: L biçimli arka plan parçaları elenir
MIN_FRAME = 0.02  # bundan büyük ve içi boş kenar kümesi çerçevedir
FRAME_FILL = 0.25
MAX_REGIONS = 48
SHAPE_GAP = 5  # bu kadar yakın kenarlar tek şekildir (harfler → sözcük)

_Box = tuple[int, int, int, int, int]  # x1, y1, x2, y2 (dahil), hücre sayısı


def find_regions(image: Path | bytes, viewport: Bounds | None = None) -> list[Bounds]:
    """Bölgeler, görüntünün piksel koordinatlarında; yukarıdan aşağı, soldan sağa."""
    try:
        from PIL import Image, ImageChops, ImageFilter
    except ImportError:  # pragma: no cover - Pillow cihaz sürücüsüyle gelir
        return []
    data = image.read_bytes() if isinstance(image, Path) else image
    try:
        with Image.open(io.BytesIO(data)) as opened:
            full = opened.convert("RGB")
    except Exception:
        return []
    scale = max(full.size) / LONG_SIDE
    if scale <= 0:
        return []
    size = (max(1, round(full.width / scale)), max(1, round(full.height / scale)))
    small = full.resize(size, Image.Resampling.BOX)
    # Morfolojik gradyan: komşu piksellerin en açığı ile en koyusunun farkı, kanalların en büyüğü.
    spread = ImageChops.difference(
        small.filter(ImageFilter.MaxFilter(3)), small.filter(ImageFilter.MinFilter(3))
    )
    red, green, blue = spread.split()
    strength = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    edges = strength.point([255 if level >= EDGE_LEVEL else 0 for level in range(256)])
    width, height = size
    total = width * height
    min_side = max(3, round(MIN_SIDE * LONG_SIDE))

    def usable(box: _Box) -> bool:
        w, h = box[2] - box[0] + 1, box[3] - box[1] + 1
        return w >= min_side and h >= min_side and w * h <= MAX_AREA * total

    faces = [
        box
        for box in _components(edges.tobytes(), width, height, wanted=0)
        if usable(box) and box[4] >= MIN_FACE * total and box[4] >= MIN_FILL * _area(box)
    ]
    # Pencere çerçevesi ve tahta çizgileri çıkarılır: yakınındaki yazı ve simge onlara yapışmasın.
    marks = Image.frombytes("L", size, _without_frames(edges.tobytes(), width, height))
    # Yazının harfleri tek şekilde birleşsin; yatayda genişletmek satırları birbirine katmaz.
    joined = marks
    for step in range(1, SHAPE_GAP // 2 + 1):
        for offset in (-step, step):
            joined = ImageChops.lighter(joined, ImageChops.offset(marks, offset, 0))
    shapes = [box for box in _components(joined.tobytes(), width, height, wanted=255) if usable(box)]
    held = {face: [s for s in shapes if _area(s) < _area(face) and _center_inside(s, face)] for face in faces}
    # İçinde birden çok şekil olan yüzey paneldir (açılır menü, araç çubuğu): düğmeler içindekilerdir.
    buttons = [face for face in faces if len(held[face]) < 2]
    covered = {s for face in buttons for s in held[face]}
    covered |= {s for s in shapes for face in buttons if _area(s) >= _area(face) and _center_inside(face, s)}
    shapes = [s for s in shapes if s not in covered]
    found = []
    for box in sorted(buttons + shapes, key=_area, reverse=True)[:MAX_REGIONS]:
        bounds = Bounds(
            x1=round(box[0] * scale),
            y1=round(box[1] * scale),
            x2=min(full.width, round((box[2] + 1) * scale)),
            y2=min(full.height, round((box[3] + 1) * scale)),
        )
        if viewport is None or _holds(viewport, bounds):
            found.append(bounds)
    return sorted(found, key=lambda b: (b.y1, b.x1))


def _components(cells: bytes, width: int, height: int, wanted: int) -> list[_Box]:
    return [_frame(members, width) for members in _members(cells, width, height, wanted)]


def _frame(members: list[int], width: int) -> _Box:
    columns = [cell % width for cell in members]
    return min(columns), min(members) // width, max(columns), max(members) // width, len(members)


def _members(cells: bytes, width: int, height: int, wanted: int) -> Iterator[list[int]]:
    """4-komşu bağlı bileşenlerin hücreleri."""
    seen = bytearray(len(cells))
    for start, value in enumerate(cells):
        if value != wanted or seen[start]:
            continue
        seen[start] = 1
        members = [start]
        for cell in members:  # liste gezilirken büyür
            x = cell % width
            for near, inside in (
                (cell - 1, x > 0),
                (cell + 1, x < width - 1),
                (cell - width, cell >= width),
                (cell + width, cell < width * (height - 1)),
            ):
                if inside and cells[near] == wanted and not seen[near]:
                    seen[near] = 1
                    members.append(near)
        yield members


def _without_frames(cells: bytes, width: int, height: int) -> bytes:
    """Büyük ya da içi boş kenar kümeleri (tahta, pencere çerçevesi) silinmiş kenar haritası."""
    out = bytearray(cells)
    total = width * height
    for members in _members(cells, width, height, 255):
        area = _area(_frame(members, width))
        if area > MAX_AREA * total or (area > MIN_FRAME * total and len(members) < FRAME_FILL * area):
            for cell in members:
                out[cell] = 0
    return bytes(out)


def _area(box: _Box) -> int:
    return (box[2] - box[0] + 1) * (box[3] - box[1] + 1)


def _center_inside(inner: _Box, outer: _Box) -> bool:
    x, y = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] <= x <= outer[2] and outer[1] <= y <= outer[3]


def _holds(viewport: Bounds, bounds: Bounds) -> bool:
    x, y = bounds.center
    return viewport.x1 <= x < viewport.x2 and viewport.y1 <= y < viewport.y2
