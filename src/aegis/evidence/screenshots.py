"""Ekran görüntüsü politikası — TDD-1 §16.1, TDD-2 §13, ADR 0022.

Her aksiyonda DEĞİL (Android'de 150–400 ms): (a) yeni ekran hash'inde, (b) bulgu anında,
(c) halka tampon için her N aksiyonda.

**Güvenli pencere:** `FLAG_SECURE` pencerelerde ekran görüntüsü siyah gelir; bu bir hata değildir.
Görüntü tamamen tek renk ve koyuysa açıklamaya not düşülür, kanıt yine UI ağacından okunur.
"""

from __future__ import annotations

import io

from aegis.core.config import EvidenceSection

SECURE_NOTE = "ekran görüntüsü siyah: güvenli pencere (FLAG_SECURE) olası; içerik için UI ağacına bakın"


class ScreenshotPolicy:
    def __init__(self, config: EvidenceSection) -> None:
        self.config = config
        self._since = 0

    def should_capture(self, new_screen: bool) -> bool:
        """Her gözlemde (aksiyon başına bir kez) çağrılır."""
        self._since += 1
        every = self.config.screenshot_every_n_actions
        if (new_screen and self.config.screenshot_on_new_screen) or (every and self._since >= every):
            self._since = 0
            return True
        return False


def looks_black(png: bytes) -> bool:
    """Düz siyah mı? (Pillow varsa — Android eklentisiyle gelir; yoksa her zaman False.)"""
    try:
        from PIL import Image, ImageStat
    except ImportError:  # pragma: no cover - Pillow her kurulumda yok
        return False
    try:
        with Image.open(io.BytesIO(png)) as image:
            stat = ImageStat.Stat(image.convert("L").resize((64, 64)))
    except Exception:
        return False
    return bool(stat.var[0] < 1.0 and stat.mean[0] < 8)
