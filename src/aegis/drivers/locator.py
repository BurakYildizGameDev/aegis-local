"""Platformdan bağımsız locator çözümleme ve öğe kimliği üretimi (ADR 0042 §1).

`LocatorResolver`: `Locator` → `ScreenState` içindeki konum; öncelik
resource_id → content_desc → (class_name + text) → structural_path → bounds.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from aegis.core.models import Bounds, Locator, ScreenState, UIElement


@dataclass(frozen=True)
class Resolution:
    bounds: Bounds
    resolved_by: str
    element: UIElement | None


class LocatorResolver:
    @staticmethod
    def resolve(locator: Locator, screen: ScreenState) -> Resolution | None:
        elements = screen.elements

        def pick(candidates: list[UIElement], how: str) -> Resolution | None:
            if not candidates:
                return None
            if len(candidates) > 1:  # eşitlikte yapısal yol, sonra en yakın sınır
                same_path = [e for e in candidates if e.locator.structural_path == locator.structural_path]
                candidates = same_path or sorted(candidates, key=lambda e: distance(e.bounds, locator.bounds))
            chosen = candidates[0]
            return Resolution(chosen.bounds, how, chosen)

        if locator.resource_id:
            found = pick([e for e in elements if e.locator.resource_id == locator.resource_id], "resource_id")
            if found:
                return found
        if locator.content_desc:
            found = pick(
                [e for e in elements if e.locator.content_desc == locator.content_desc], "content_desc"
            )
            if found:
                return found
        if locator.text:
            found = pick(
                [
                    e
                    for e in elements
                    if e.locator.class_name == locator.class_name and e.text == locator.text
                ],
                "text",
            )
            if found:
                return found
        by_path = [
            e
            for e in elements
            if e.locator.structural_path == locator.structural_path
            and e.locator.class_name == locator.class_name
        ]
        if by_path:
            return Resolution(by_path[0].bounds, "structural_path", by_path[0])
        if locator.bounds.is_valid:
            return Resolution(locator.bounds, "bounds", None)
        return None


def distance(a: Bounds, b: Bounds) -> int:
    (ax, ay), (bx, by) = a.center, b.center
    return abs(ax - bx) + abs(ay - by)


def element_id_for(locator: Locator) -> str:
    key = "|".join(
        [
            locator.resource_id or "",
            locator.content_desc or "",
            locator.class_name,
            locator.structural_path,
            locator.text or "",
        ]
    )
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
