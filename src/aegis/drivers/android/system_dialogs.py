"""Sistem diyaloglarını tanıma ve kapatma politikası — TDD-2 §6.10.

`classify()` saf fonksiyondur (ekran öğelerinden); `decide()` politika + tohumlu üreteçle hangi
düğmeye basılacağını seçer. Seçim sürücü tarafından `DeviceEvent(SYSTEM_DIALOG)` olarak bildirilir.
Desenler İngilizce + Türkçe'dir (emülatör dilini İngilizce tutmak tanımayı en güvenilir yapar).
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from enum import StrEnum

from aegis.core.config import PermissionDialogPolicy
from aegis.core.models import UIElement
from aegis.drivers.android.file_picker import PACKAGES as DOCUMENTS_UI_PACKAGES

PERMISSION_PACKAGES = frozenset(
    {"com.google.android.permissioncontroller", "com.android.permissioncontroller"}
)
CRASH_PACKAGES = frozenset({"android", "com.android.systemui"})
VPN_DIALOGS = "com.android.vpndialogs"
VPN_CANCEL_ID = "button2"  # `android:id/button2`: "İptal"
SETTINGS = "com.android.settings"  # "Uygulama Bluetooth'u açmak istiyor" penceresi buradan gelir

_CRASH_TEXT = re.compile(r"keeps stopping|has stopped|durduruldu|durmaya devam", re.IGNORECASE)
_ANR_TEXT = re.compile(r"isn['’]t responding|is not responding|yanıt vermiyor", re.IGNORECASE)

# Tercih sırası: önce kalıcı/ön plan izni, sonra tek seferlik.
ALLOW_IDS = (
    "permission_allow_foreground_only_button",
    "permission_allow_button",
    "permission_allow_one_time_button",
    "permission_allow_all_button",
)
DENY_IDS = ("permission_deny_button", "permission_deny_and_dont_ask_again_button")


class DialogKind(StrEnum):
    APP_CRASH = "app_crash"
    APP_ANR = "app_anr"
    PERMISSION = "permission"
    DOCUMENTS_UI = "documents_ui"
    VPN_CONSENT = "vpn_consent"
    BLUETOOTH = "bluetooth"


@dataclass(frozen=True)
class SystemDialog:
    kind: DialogKind
    package: str
    message: str
    buttons: dict[str, UIElement] = field(default_factory=dict)  # kısa id → öğe


@dataclass(frozen=True)
class DialogDecision:
    choice: str  # "allow" | "deny" | "close" | "wait" | "back" | "cancel"
    button: UIElement | None  # None → BACK tuşu


def _short_id(element: UIElement) -> str:
    rid = element.locator.resource_id or ""
    return rid.rsplit("/", 1)[-1]


def classify(
    elements: tuple[UIElement, ...] | list[UIElement], foreground_package: str
) -> SystemDialog | None:
    by_pkg: dict[str, list[UIElement]] = {}
    for element in elements:
        by_pkg.setdefault(str(element.attributes.get("package", "")), []).append(element)

    if foreground_package in PERMISSION_PACKAGES or any(p in by_pkg for p in PERMISSION_PACKAGES):
        pkg = (
            foreground_package
            if foreground_package in PERMISSION_PACKAGES
            else next(p for p in PERMISSION_PACKAGES if p in by_pkg)
        )
        items = by_pkg.get(pkg, [])
        buttons = {_short_id(e): e for e in items if _short_id(e) in (*ALLOW_IDS, *DENY_IDS)}
        if buttons:
            message = next((e.text for e in items if _short_id(e) == "permission_message"), "")
            return SystemDialog(DialogKind.PERMISSION, pkg, message, buttons)

    vpn = by_pkg.get(VPN_DIALOGS, [])
    cancel = next((e for e in vpn if _short_id(e) == VPN_CANCEL_ID), None)
    if cancel is not None:
        message = _first(" ".join(e.text for e in vpn if e.text and not e.clickable))
        return SystemDialog(DialogKind.VPN_CONSENT, VPN_DIALOGS, message, {VPN_CANCEL_ID: cancel})

    # Ayarlar'ın kendi sayfaları değil, yalnız iki düğmeli soru penceresi (ADR 0079).
    items = by_pkg.get(SETTINGS, []) if foreground_package == SETTINGS else []
    message = next((e.text for e in items if e.locator.resource_id == "android:id/message"), "")
    answers = {_short_id(e): e for e in items if _short_id(e) in {"button1", "button2"}}
    if "bluetooth" in message.casefold() and len(answers) == 2:
        return SystemDialog(DialogKind.BLUETOOTH, SETTINGS, _first(message), answers)

    for pkg in CRASH_PACKAGES:
        items = by_pkg.get(pkg, [])
        if not items:
            continue
        texts = " ".join(e.text for e in items)
        buttons = {_short_id(e): e for e in items if _short_id(e).startswith("aerr_")}
        if "aerr_wait" in buttons or _ANR_TEXT.search(texts):
            return SystemDialog(DialogKind.APP_ANR, pkg, _first(texts), buttons)
        if _CRASH_TEXT.search(texts) or "aerr_close" in buttons:
            return SystemDialog(DialogKind.APP_CRASH, pkg, _first(texts), buttons)

    if foreground_package in DOCUMENTS_UI_PACKAGES:
        return SystemDialog(DialogKind.DOCUMENTS_UI, foreground_package, "")
    return None


def _first(text: str) -> str:
    return text.strip()[:200]


@dataclass
class DialogState:
    """Politika hafızası: ANR'de bir kez bekle, sonra kapat."""

    anr_waits: int = 0
    max_anr_waits: int = 1


def decide(
    dialog: SystemDialog, policy: PermissionDialogPolicy, rng: random.Random, state: DialogState
) -> DialogDecision:
    buttons = dialog.buttons
    if dialog.kind is DialogKind.PERMISSION:
        allow = rng.random() < policy.allow
        order = ALLOW_IDS if allow else DENY_IDS
        for key in order:
            if key in buttons:
                return DialogDecision("allow" if allow else "deny", buttons[key])
        fallback = next(iter(buttons.values()), None)
        return DialogDecision("allow" if allow else "deny", fallback)
    if dialog.kind is DialogKind.BLUETOOTH:
        allow = rng.random() < policy.allow
        return DialogDecision("allow" if allow else "deny", buttons["button1" if allow else "button2"])
    if dialog.kind is DialogKind.APP_ANR:
        if state.anr_waits < state.max_anr_waits and "aerr_wait" in buttons:
            state.anr_waits += 1
            return DialogDecision("wait", buttons["aerr_wait"])
        state.anr_waits = 0
        return DialogDecision("close", buttons.get("aerr_close"))
    if dialog.kind is DialogKind.APP_CRASH:
        return DialogDecision("close", buttons.get("aerr_close"))
    if dialog.kind is DialogKind.VPN_CONSENT:
        # Geri tuşunu yok sayar. Politikaya bakılmaz: onay bütün trafiği uygulamaya verirdi (ADR 0067).
        return DialogDecision("cancel", buttons[VPN_CANCEL_ID])
    return DialogDecision("back", None)
