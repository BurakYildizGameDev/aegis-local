from __future__ import annotations

import random

from aegis.core.config import PermissionDialogPolicy
from aegis.drivers.android.system_dialogs import VPN_DIALOGS, DialogKind, DialogState, classify, decide
from aegis.drivers.android.ui import parse_hierarchy

from .fakes import fixture

PKG = "com.aegis.target"
PERM = "com.google.android.permissioncontroller"


def elements(name: str) -> list:  # type: ignore[type-arg]
    return parse_hierarchy(fixture(name), PKG, (), (1080, 2400))


def test_classify_fixtures() -> None:
    perm = classify(elements("ui_permission_dialog.xml"), PERM)
    assert perm is not None
    assert perm.kind is DialogKind.PERMISSION
    assert "notifications" in perm.message
    assert set(perm.buttons) == {"permission_allow_button", "permission_deny_button"}
    crash = classify(elements("ui_crash_dialog.xml"), "android")
    assert crash is not None
    assert crash.kind is DialogKind.APP_CRASH
    assert "keeps stopping" in crash.message
    anr = classify(elements("ui_anr_dialog.xml"), "android")
    assert anr is not None
    assert anr.kind is DialogKind.APP_ANR
    assert classify(elements("ui_view_login.xml"), PKG) is None
    docs = classify([], "com.android.documentsui")
    assert docs is not None
    assert docs.kind is DialogKind.DOCUMENTS_UI


def test_turkish_crash_text_without_ids() -> None:
    xml = fixture("ui_crash_dialog.xml").replace(
        "AegisTarget keeps stopping", "AegisTarget durmaya devam ediyor"
    )
    xml = xml.replace("android:id/aerr_", "android:id/x_")
    dialog = classify(parse_hierarchy(xml, PKG), "android")
    assert dialog is not None
    assert dialog.kind is DialogKind.APP_CRASH


def test_permission_policy_is_seeded() -> None:
    dialog = classify(elements("ui_permission_dialog.xml"), PERM)
    assert dialog is not None
    always = decide(dialog, PermissionDialogPolicy(allow=1.0, deny=0.0), random.Random(1), DialogState())
    assert always.choice == "allow"
    assert always.button is not None
    assert always.button.locator.resource_id.endswith("permission_allow_button")  # type: ignore[union-attr]
    never = decide(dialog, PermissionDialogPolicy(allow=0.0, deny=1.0), random.Random(1), DialogState())
    assert never.choice == "deny"
    policy = PermissionDialogPolicy()
    first = [decide(dialog, policy, random.Random(7), DialogState()).choice for _ in range(3)]
    again = [decide(dialog, policy, random.Random(7), DialogState()).choice for _ in range(3)]
    assert first == again
    rng = random.Random(42)
    choices = [decide(dialog, policy, rng, DialogState()).choice for _ in range(500)]
    assert 0.7 < choices.count("allow") / 500 < 0.9


def test_permission_without_known_buttons_falls_back() -> None:
    dialog = classify(elements("ui_permission_dialog.xml"), PERM)
    assert dialog is not None
    only_deny = dialog.__class__(
        dialog.kind, dialog.package, "", {"permission_deny_button": dialog.buttons["permission_deny_button"]}
    )
    decision = decide(only_deny, PermissionDialogPolicy(allow=1.0, deny=0.0), random.Random(0), DialogState())
    assert decision.choice == "allow"
    assert decision.button is not None  # izin düğmesi yoksa eldeki düğme


def test_anr_waits_once_then_closes() -> None:
    dialog = classify(elements("ui_anr_dialog.xml"), "android")
    assert dialog is not None
    state = DialogState()
    policy = PermissionDialogPolicy()
    assert decide(dialog, policy, random.Random(0), state).choice == "wait"
    assert decide(dialog, policy, random.Random(0), state).choice == "close"
    assert decide(dialog, policy, random.Random(0), state).choice == "wait"  # yeni ANR döngüsü


def test_crash_and_documents_decisions() -> None:
    crash = classify(elements("ui_crash_dialog.xml"), "android")
    assert crash is not None
    decision = decide(crash, PermissionDialogPolicy(), random.Random(0), DialogState())
    assert decision.choice == "close"
    assert decision.button is not None
    docs = classify([], "com.android.documentsui")
    assert docs is not None
    assert decide(docs, PermissionDialogPolicy(), random.Random(0), DialogState()).button is None


def test_vpn_consent_is_always_cancelled() -> None:
    """Gece turu (Intra, Yggdrasil): pencerenin öğeleri okunmuyordu, geri tuşu da kapatmıyordu."""
    dialog = classify(elements("ui_vpn_dialog.xml"), VPN_DIALOGS)
    assert dialog is not None
    assert dialog.kind is DialogKind.VPN_CONSENT
    assert "Connection request" in dialog.message
    allow = PermissionDialogPolicy(allow=1.0, deny=0.0)
    decision = decide(dialog, allow, random.Random(0), DialogState())
    assert decision.choice == "cancel"
    assert decision.button is not None
    assert decision.button.locator.resource_id == "android:id/button2"
    assert classify([], VPN_DIALOGS) is None  # düğme okunamadıysa körlemesine dokunulmaz


def test_only_the_bluetooth_question_of_settings_is_a_dialog() -> None:
    shown = elements("ui_bluetooth_enable.xml")
    dialog = classify(shown, "com.android.settings")
    assert dialog is not None
    assert dialog.kind is DialogKind.BLUETOOTH
    no = decide(dialog, PermissionDialogPolicy(allow=0.0, deny=1.0), random.Random(0), DialogState())
    assert no.button is not None
    assert (no.choice, no.button.text) == ("deny", "Deny")
    rest = [e for e in shown if e.locator.resource_id != "android:id/button2"]
    assert classify(rest, "com.android.settings") is None  # Ayarlar'ın kendi sayfası
