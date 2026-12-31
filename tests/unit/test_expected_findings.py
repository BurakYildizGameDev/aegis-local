"""AegisTarget tespit matrisi dosyasının (TDD-2 §15.2) yapısal doğrulaması."""

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml

PATH = Path(__file__).resolve().parents[2] / "test-targets/android/AegisTarget/expected_findings.yaml"
STATUSES = {"planned", "injected", "verified"}
PHASES = {f"A{n}" for n in range(17)} | {"29d", "29e", "34", "36"}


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


def test_profile_accessibility_findings_are_matched_and_excluded() -> None:
    """A11Y kayıtları doğru eşleşir ve ters eşleşmeler negatiftir."""
    data = _load()
    extra = {item["id"]: item for item in data["extra"]}
    assert extra["X16"]["rule_id"] == "UX-A11Y-001"
    assert extra["X16"]["match"] == "profile_photo"
    assert extra["X17"]["rule_id"] == "UX-A11Y-002"
    assert extra["X17"]["match"] == "profile_info"
    negative = {(item["rule_id"], item.get("match")) for item in data["negative"]}
    assert ("UX-A11Y-001", "profile_info") in negative
    assert ("UX-A11Y-002", "profile_photo") in negative


def test_profile_accessibility_layout_matches_findings() -> None:
    """Profil düğmelerinin ad ve dokunma alanı XML'de doğrulanır."""
    layout = PATH.parents[0] / "app/src/main/res/layout/activity_profile.xml"
    root = ET.parse(layout).getroot()
    namespace = "{http://schemas.android.com/apk/res/android}"
    buttons = {
        node.attrib[f"{namespace}id"].rsplit("/", maxsplit=1)[-1]: node for node in root.iter("ImageButton")
    }
    photo = buttons["profile_photo"].attrib
    info = buttons["profile_info"].attrib
    assert f"{namespace}contentDescription" not in photo
    assert int(photo[f"{namespace}layout_width"].removesuffix("dp")) >= 48
    assert int(photo[f"{namespace}layout_height"].removesuffix("dp")) >= 48
    assert f"{namespace}contentDescription" in info
    assert int(info[f"{namespace}layout_width"].removesuffix("dp")) < 48
    assert int(info[f"{namespace}layout_height"].removesuffix("dp")) < 48


def test_profile_volume_key_finding_matches_source() -> None:
    """X18 kaydı ProfileActivity.onKeyDown ses artırma çökmesiyle eşleşir."""
    extra = {item["id"]: item for item in _load()["extra"]}
    assert extra["X18"]["rule_id"] == "STAB-CRASH-001"
    assert extra["X18"]["match"] == "ProfileActivity.onKeyDown"
    activity = PATH.parents[0] / "app/src/main/java/com/aegis/target/ProfileActivity.kt"
    source = activity.read_text(encoding="utf-8")
    assert "onKeyDown" in source
    assert "KEYCODE_VOLUME_UP" in source
