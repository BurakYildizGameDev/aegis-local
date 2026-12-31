"""AegisTarget tespit matrisi dosyasının (TDD-2 §15.2) yapısal doğrulaması."""

from pathlib import Path
from typing import Any

import yaml

PATH = Path(__file__).resolve().parents[2] / "test-targets/android/AegisTarget/expected_findings.yaml"
STATUSES = {"planned", "injected", "verified"}
PHASES = {f"A{n}" for n in range(17)} | {"29d", "29e"}


def _load() -> dict[str, Any]:
    data = yaml.safe_load(PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_header() -> None:
    data = _load()
    assert data["version"] == 1
    assert data["app"] == "com.aegis.target"


def test_expected_ids_are_t01_to_t18_unique() -> None:
    ids = [item["id"] for item in _load()["expected"]]
    assert ids == [f"T{n:02d}" for n in range(1, 19)]


def test_expected_items_are_well_formed() -> None:
    data = _load()
    extra = data.get("extra") or []
    assert [item["id"] for item in extra] == [f"X{n:02d}" for n in range(1, len(extra) + 1)]
    for item in [*data["expected"], *extra]:
        assert item["rule_id"], item
        assert item["status"] in STATUSES, item
        assert item["inject"] in PHASES, item
        assert set(item["verify"]) <= PHASES, item


def test_negative_items_have_status() -> None:
    for item in _load()["negative"]:
        assert item["rule_id"], item
        assert item["status"] in STATUSES, item
