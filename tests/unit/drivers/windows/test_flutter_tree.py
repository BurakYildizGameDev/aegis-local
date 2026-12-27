"""Yeni açılan Flutter penceresinin geç kurulan UIA ağacı (ADR 0068)."""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis.drivers.windows.types import RawNode, RawTree

from .test_driver_jab import _driver

VIEW = RawNode(control_type=50033, class_name="FLUTTERVIEW", rect=(0, 0, 800, 600))
SIGN_IN = RawNode(
    control_type=50000, name="Sign in", rect=(10, 10, 90, 40), patterns=frozenset({"invoke"}), pid=42
)


def _tree(*views: RawNode) -> RawTree:
    return RawTree(root=RawNode(control_type=50032, name="App", rect=(0, 0, 800, 600), children=views))


READY = _tree(
    RawNode(control_type=50033, class_name="FLUTTERVIEW", rect=(0, 0, 800, 600), children=(SIGN_IN,))
)


class Uia:
    def __init__(self, *trees: RawTree) -> None:
        self.trees = list(trees)
        self.reads = 0

    def read_window(self, hwnd: int, *, max_depth: int, max_elements: int) -> RawTree:
        self.reads += 1
        return self.trees.pop(0) if len(self.trees) > 1 else self.trees[0]


def test_first_read_waits_for_the_flutter_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drv, _, _ = _driver(tmp_path, monkeypatch, None, mode="never")
    drv.uia = Uia(_tree(VIEW), _tree(VIEW), READY)  # type: ignore[assignment]
    screen = drv.get_screen()
    assert screen.tree_available
    assert drv._flutter_seen  # çökme sınıflaması buna bakar (ADR 0069)
    assert drv.clock.now() == pytest.approx(10.5)


def test_flutter_wait_is_bounded_and_spent_once_per_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drv, _, _ = _driver(tmp_path, monkeypatch, None, mode="never")
    drv.uia = Uia(_tree(VIEW))  # type: ignore[assignment]
    assert not drv.get_screen().tree_available
    assert drv.clock.now() == pytest.approx(12.0)
    drv.get_screen()
    assert drv.clock.now() == pytest.approx(12.0)


def test_other_blind_windows_are_not_delayed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drv, _, _ = _driver(tmp_path, monkeypatch, None, mode="never")
    assert not drv.get_screen().tree_available
    assert drv.clock.now() == pytest.approx(10.0)
