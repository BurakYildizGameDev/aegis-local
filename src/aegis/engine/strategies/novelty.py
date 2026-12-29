"""Denenmemiş adaylar arasında öncelik (ADR 0083).

Ölçüldü (398 gerçek uygulama kaydı): bir öğeye ilk dokunuşların %28'i yeni ekran getirdi; aynı öğeye ekranın
başka bir halinde dokunmak %16, aynı listenin dördüncü ve sonraki satırları %13. Uygulamaların çoğunda keşif
süresi bütün öğelere yetmiyor, bu yüzden hiç görülmemiş öğe öne alınır. Tanıdık olanlar atlanmaz, sona kalır.
"""

from __future__ import annotations

from aegis.core.models import Action, ActionType
from aegis.engine.strategies.candidates import Candidate

ROWS_TRIED = 3  # aynı listede bu kadar satır denendiyse kalanlar tanıdık sayılır


class Novelty:
    def __init__(self) -> None:
        self._known: set[tuple[str, ...]] = set()
        self._rows: dict[tuple[str, ...], int] = {}

    def freshest(self, screen_hash: str, window: str, untried: list[Candidate]) -> list[Candidate]:
        """Hiç görülmemiş öğelerin adayları; yoksa hepsi."""
        return [c for c in untried if not self._familiar(screen_hash, window, c.action)] or untried

    def note(self, screen_hash: str, window: str, action: Action) -> None:
        if (key := _element(window, action)) is None:
            return
        self._known.add(key)
        row = _row(screen_hash, action)
        self._rows[row] = self._rows.get(row, 0) + 1

    def _familiar(self, screen_hash: str, window: str, action: Action) -> bool:
        key = _element(window, action)
        if key is None:
            return False
        return key in self._known or self._rows.get(_row(screen_hash, action), 0) >= ROWS_TRIED


def _element(window: str, action: Action) -> tuple[str, ...] | None:
    """Öğenin ekranın halinden bağımsız kimliği; ekranı döndürmek pencerede bir kez yenidir."""
    if action.type is ActionType.ROTATE:
        return window, "rotate"
    target = action.target
    if action.type is not ActionType.TAP or target is None:
        return None
    place = target.resource_id or target.structural_path or ""
    return window, place, target.class_name or "", target.text or target.content_desc or ""


def _row(screen_hash: str, action: Action) -> tuple[str, ...]:
    target = action.target
    if target is None:
        return screen_hash, "rotate"
    parent = (target.structural_path or "").rpartition("/")[0]
    return screen_hash, parent, target.class_name or "", target.resource_id or ""
