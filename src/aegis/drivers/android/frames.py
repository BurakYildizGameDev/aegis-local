"""Oyun yüzeyinin ürettiği kareler (`dumpsys SurfaceFlinger --latency`) — Faz 22b, ADR 0058.

`dumpsys gfxinfo` yalnız Android'in kendi çizdiği arayüzü sayar; SurfaceView kullanan oyunda hep 0 döner
(ölçüldü, API 30 ve 34). Buradaki sayım oyunun kendi yüzeyindendir.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

_WRAPPED = re.compile(r"^RequestedLayerState\{(.+?) (?:parentId|relativeParentId|z)=")
_SURFACE = re.compile(
    r"^(?:[0-9a-f]+ )?SurfaceView"
)  # API 36 başa pencere kimliği koyar: "487a77 SurfaceView[…"
_NOT_PRESENTED = 9223372036854775807  # kare henüz ekrana gelmedi


@dataclass(frozen=True)
class FrameSample:
    new_frames: int  # önceki örnekten beri (en çok ~127: sistemin tuttuğu kadar)
    per_second: float


def surface_layer(listing: str, package: str) -> str | None:
    """Uygulamanın çizim yüzeyi. API 34'te kareler `(BLAST)` katmanındadır, API 30'da tek katman vardır."""
    names = []
    for line in listing.splitlines():
        found = _WRAPPED.match(line.strip())
        name = found.group(1) if found else line.strip()
        if _SURFACE.match(name) and package in name:
            names.append(name)
    blast = [n for n in names if "(BLAST)" in n]
    return (blast or names or [None])[-1]


def parse_latency(text: str) -> tuple[int, ...]:
    """Karelerin ekrana geldiği anlar (ns). İlk satır tazeleme süresidir."""
    out = []
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) == 3 and fields[1].isdigit() and 0 < int(fields[1]) < _NOT_PRESENTED:
            out.append(int(fields[1]))
    return tuple(out)


class FrameCounter:
    """`query`: cihazda salt okunur komut çalıştırıp çıktısını döndürür."""

    def __init__(self, query: Callable[..., str]) -> None:
        self._query = query
        self._layer: str | None = None
        self._last = 0

    def sample(self, package: str) -> FrameSample | None:
        """None: çizim yüzeyi ya da kare kaydı yok, ya da bu yüzeye ilk kez bakılıyor."""
        layer = surface_layer(self._query("dumpsys", "SurfaceFlinger", "--list"), package)
        frames = parse_latency(self._query("dumpsys", "SurfaceFlinger", "--latency", layer)) if layer else ()
        if not frames:  # kayıt okunamadı: "hiç kare yok" sayılmaz
            self._layer = None
            return None
        known, last = layer == self._layer, self._last
        self._layer = layer
        self._last = max((last if known else 0, *frames))
        if not known:
            return None
        new = [f for f in frames if f > last]
        span = (new[-1] - new[0]) / 1e9 if len(new) > 1 else 0.0
        return FrameSample(len(new), round((len(new) - 1) / span, 1) if span > 0 else 0.0)
