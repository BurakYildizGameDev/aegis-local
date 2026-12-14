"""A15 cihaz ölçütleri — yetkilendirme testi gerçek emülatörde, gerçek backend ile (ADR 0008):

- A'nın eklediği not B'nin kimliğiyle okunuyor (T17, canary ile kesin),
- yönetici özeti kimliksiz okunuyor (T18),
- ikinci kullanıcı uygulamadan giriş yapar; token'lar ve parolalar hiçbir maskeli dosyaya yazılmaz,
- cihaz ayarları özgün hâline döner.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

pytest.importorskip("mitmproxy")

from aegis.cli.network import network_oracles
from aegis.core.models import ActionType
from aegis.drivers.android.adb import AdbClient

from .test_android_a6_device import LOGIN_FLOW, ROOT
from .test_android_a13_device import (
    AEGIS_APK,
    PKG,
    Scripted,
    _ca_embedded,
    capture_run,
    network_state,
    running_backend,
)

pytestmark = [
    pytest.mark.device,
    pytest.mark.timeout(240),
    pytest.mark.skipif(not AEGIS_APK.is_file(), reason="AegisTarget derlenmemiş"),
]
CANARY = "AGC-7f3a91-0042-x9"
SECOND_PASSWORD = "Aegis-2027"


def flows_with_second_user() -> dict[str, object]:
    second = copy.deepcopy(LOGIN_FLOW["login"])
    second["when"] = ["authz_user_b"]
    second["steps"][0]["value"] = "demo2@aegis.test"
    second["steps"][1]["value"] = SECOND_PASSWORD
    return {**LOGIN_FLOW, "login_user_b": second}


def test_t17_and_t18(adb: AdbClient, tmp_path: Path) -> None:
    if not _ca_embedded():
        pytest.skip("debug APK'da bu bilgisayarın CA'sı yok (AegisTarget README, `aegis cert export`)")
    before = network_state(adb)
    script = [
        (ActionType.TAP, "new_note", {}),
        (ActionType.INPUT_TEXT, f"{PKG}:id/note_title", {"payload": CANARY}),
        (ActionType.TAP, f"{PKG}:id/save_button", {}),
        (ActionType.TAP, "settings_button", {}),
    ]
    with running_backend():
        report, events = capture_run(
            adb,
            tmp_path,
            AEGIS_APK,
            30,
            strategy=Scripted(script),
            oracles=network_oracles(),
            setup_flows=flows_with_second_user(),
            scope_file=ROOT / "scripts/ci/scope.yaml",
        )
    assert network_state(adb) == before
    found = {f.rule_id: f for f in report.findings if f.rule_id.startswith("AUTHZ-")}
    assert set(found) == {"AUTHZ-IDOR-001", "AUTHZ-NOAUTH-001"}
    assert found["AUTHZ-IDOR-001"].title.endswith("GET /notes/{id}")
    assert found["AUTHZ-IDOR-001"].confidence.value == "confirmed"
    assert found["AUTHZ-NOAUTH-001"].title.endswith("GET /admin/stats")
    assert all(f.evidence for f in found.values())

    checks = {e.data["path_template"]: e.data for e in events if e.kind == "authz_check"}
    assert checks["/notes"]["verdict"] == "protected"  # negatif kontrol: token'sız 401
    assert report.network["authz"]["user_b"] is True
    phases = [e.data["to"] for e in events if e.kind == "phase_changed"]
    assert phases[-2:] == ["authz", "teardown"]

    log = next(tmp_path.rglob("authz_flows.jsonl")).read_text(encoding="utf-8")
    assert {json.loads(line)["identity"] for line in log.splitlines()} == {"user_a", "user_b", "anonymous"}
    for path in tmp_path.rglob("*"):
        if (
            path.is_file()
            and path.name != "flows.mitm"
            and path.suffix in {".json", ".jsonl", ".html", ".txt"}
        ):
            assert SECOND_PASSWORD not in path.read_text(encoding="utf-8", errors="replace"), path
