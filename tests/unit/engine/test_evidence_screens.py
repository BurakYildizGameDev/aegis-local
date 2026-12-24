"""İçeriği aynı ekranın görüntüsü yeniden çekilmez (ADR 0022 eki)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aegis.core.clock import FakeClock
from aegis.core.config import EvidenceSection
from aegis.core.models import Bounds, Capability, ElementType, Locator, ScreenState, UIElement
from aegis.engine.evidence_collector import EvidenceCollector


class Camera:
    """Her çekimde farklı bayt (gerçek cihazda durum çubuğundaki saat gibi)."""

    shots = 0

    def capture_screenshot(self, dest: Path) -> Path:
        self.shots += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"\x89PNG" + self.shots.to_bytes(4, "big"))
        return dest


def screen(h: str, text: str, tree: bool = True) -> ScreenState:
    bounds = Bounds(x1=0, y1=0, x2=10, y2=10)
    label = UIElement(
        element_id="t",
        element_type=ElementType.TEXT,
        text=text,
        bounds=bounds,
        locator=Locator(resource_id="t", class_name="TextView", structural_path="0", bounds=bounds),
    )
    return ScreenState(
        screen_hash=h,
        abstraction_level=1,
        foreground_app="p",
        window_name=".Main",
        is_target_app=True,
        tree_available=tree,
        elements=(label,) if tree else (),
        captured_at=0.0,
    )


def collector(tmp_path: Path, **config: Any) -> tuple[EvidenceCollector, Camera]:
    camera = Camera()
    section = EvidenceSection(**{"screenshot_every_n_actions": 0, **config})
    caps = frozenset({Capability.SCREENSHOT})
    return (
        EvidenceCollector(section, tmp_path, camera, caps, FakeClock(), lambda kind, data: 0),  # type: ignore[arg-type]
        camera,
    )


def test_same_content_reuses_the_picture_and_keeps_the_order(tmp_path: Path) -> None:
    evidence, camera = collector(tmp_path)
    evidence.on_screen(screen("a", "Liste"), True)
    evidence.on_screen(screen("b", "Ayarlar"), True)
    evidence.on_screen(screen("a", "Liste"), True)
    assert camera.shots == 2
    assert evidence.summary()["reused_shots"] == 1
    # Bulgu olursa önceki ekranlar son görülme sırasındadır: ayarlar, liste.
    assert [r.evidence_id for r in evidence.store.recent_screens(2)] == ["E000002", "E000001"]
    evidence.on_screen(screen("a", "Liste (1 yeni)"), True)  # kimlik aynı, içerik farklı
    assert camera.shots == 3


def test_deleted_picture_is_taken_again(tmp_path: Path) -> None:
    evidence, camera = collector(tmp_path, ring_size=2)
    for name in ("a", "b", "c", "a"):  # "a"nın görüntüsü tampondan düştü
        evidence.on_screen(screen(name, name), True)
    assert camera.shots == 4
    assert evidence.reused_shots == 0


def test_periodic_and_treeless_pictures_are_always_taken(tmp_path: Path) -> None:
    evidence, camera = collector(tmp_path, screenshot_every_n_actions=2)
    for new in (True, False, False, False, False):  # aynı ekranda kalınıyor
        evidence.on_screen(screen("a", "Liste"), new)
    assert camera.shots == 3
    for _ in range(2):
        evidence.on_screen(screen("img:1", "", tree=False), True)
    assert camera.shots == 5
