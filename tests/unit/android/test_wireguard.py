"""A13.4 (ADR 0032): WireGuard tünelinin cihaz tarafı."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.errors import DriverError
from aegis.core.network import tunnel_name
from aegis.drivers.android.adb import CompletedCommand
from aegis.drivers.android.device_state import VPN_CLIENT, DeviceStateGuard
from aegis.drivers.android.wireguard import VpnState, WireGuardTunnel, parse_vpn

from .fakes import FakeAdb, done, fixture

PKG = "com.aegis.target"
CLIENT_UID = 10287


class Phone:
    """WireGuard uygulaması, VPN durumu ve ekran; hem adb hem uiautomator2 yerine geçer."""

    def __init__(self, uid: int = 10303, restore: bool = False) -> None:
        self.uid = uid
        self.restore = restore  # açıkken durdurulmuştu: istemci başlayınca tüneli kendisi açar
        self.up = False
        self.covered = f"{uid}-{uid}, {uid + 10000}-{uid + 10000}"
        self.owner = CLIENT_UID
        self.consent = False  # VPN izni verilmemiş
        self.dialog = False
        self.listed = True
        self.clicks = 0
        self.adb = FakeAdb()
        self.adb.shell_handler = self._shell

    def _shell(self, argv: list[str]) -> CompletedCommand | None:
        if argv[:2] == ["dumpsys", "connectivity"]:
            uids = f"Uids: <{{{self.covered}}}> OwnerUid: {self.owner}"
            line = f"NetworkAgentInfo{{ nc{{[ Transports: WIFI|VPN {uids}"
            return done(line if self.up else "NetworkAgentInfo{ nc{[ Transports: WIFI Capabilities: NOT_VPN")
        if argv[:2] == ["am", "force-stop"]:
            self.up = False
        if argv[:2] == ["am", "start"] and self.restore:
            self.up = True
        if argv[0] == "pidof":
            return done("123" if self.up else "", 0 if self.up else 1)
        return None

    # ---- uiautomator2
    def app_current(self) -> dict[str, Any]:
        return {"package": "com.android.vpndialogs" if self.dialog else VPN_CLIENT}

    def __call__(self, **query: Any) -> Any:
        def cancel(timeout: float) -> bool:
            assert query == {"resourceId": "android:id/button2"}  # onay düğmesine asla basılmaz
            self.dialog = False
            return True

        return SimpleNamespace(click_exists=cancel)

    def xpath(self, query: str) -> Any:
        assert tunnel_name(PKG) in query

        def get(timeout: float) -> Any:
            return SimpleNamespace(attrib={"checked": str(self.up).lower()}, click=self._toggle)

        return SimpleNamespace(wait=lambda timeout: self.listed, get=get)

    def _toggle(self) -> None:
        self.clicks += 1
        if self.consent:
            self.dialog = True
        else:
            self.up = not self.up


def tunnel(tmp_path: Path, phone: Phone) -> WireGuardTunnel:
    guard = DeviceStateGuard.create(phone.adb, tmp_path / "guard.json", "r", "emulator-5554", "2026-12-13")
    uids = {PKG: phone.uid, VPN_CLIENT: CLIENT_UID}
    return WireGuardTunnel(phone.adb, guard, FakeClock(), lambda: phone, uids.__getitem__, PKG)


def test_real_dumpsys_is_parsed() -> None:
    state = parse_vpn(fixture("dumpsys_connectivity_vpn.txt"))
    assert state == VpnState(CLIENT_UID, ((10303, 10303), (20303, 20303)))
    assert state.only(10303)
    assert not state.only(10304)
    assert not VpnState(1, ((10000, 10999),)).only(10303)
    assert parse_vpn(fixture("dumpsys_connectivity_vpn_api30.txt")) == VpnState(10170, ((10173, 10173),))
    without = [line for line in fixture("dumpsys_connectivity_vpn.txt").splitlines() if "tun0" not in line]
    assert len(without) == 2
    assert parse_vpn("\n".join(without)) is None  # NOT_VPN yeteneği VPN sayılmaz


def test_tunnel_is_switched_on_and_guarded(tmp_path: Path) -> None:
    phone = Phone()
    wg = tunnel(tmp_path, phone)
    wg.start()
    assert (phone.up, phone.clicks) == (True, 1)
    wg.start()  # yeniden kurulumdan sonra: ikinci guard girdisi yazılmaz
    assert [(e.kind, e.key) for e in wg.guard.data.entries] == [("vpn", VPN_CLIENT)]
    assert not wg.guard.is_clean()
    assert wg.guard.restore_network() == []
    assert not phone.up
    assert wg.guard.is_clean()


def test_tunnel_restored_by_the_client_is_not_switched_off(tmp_path: Path) -> None:
    phone = Phone(restore=True)
    tunnel(tmp_path, phone).start()
    assert (phone.up, phone.clicks) == (True, 0)


def test_missing_consent_is_explained_and_dialog_closed(tmp_path: Path) -> None:
    phone = Phone()
    phone.consent = True
    with pytest.raises(DriverError, match="VPN izni verilmemiş"):
        tunnel(tmp_path, phone).start()
    assert not phone.dialog

    phone.dialog = True  # önceki denemeden kalan pencere
    phone.consent = False
    tunnel(tmp_path, phone).start()
    assert phone.up


def test_problems_are_explained(tmp_path: Path) -> None:
    phone = Phone()
    phone.listed = False
    with pytest.raises(DriverError, match=r"aegis-[0-9a-f]{6}` tüneli yok.*aegis net wireguard"):
        tunnel(tmp_path, phone).start()

    phone = Phone()
    phone.covered = "10000-19999"  # IncludedApplications silinmiş
    with pytest.raises(DriverError, match="başka uygulamaları da kapsıyor"):
        tunnel(tmp_path, phone).start()

    phone = Phone()
    phone.covered = "10111-10111"  # eski kurulumun uid'si
    with pytest.raises(DriverError, match="kapsamıyor"):
        tunnel(tmp_path, phone).start()

    phone = Phone()
    phone.up, phone.owner = True, 10999
    wg = tunnel(tmp_path, phone)
    with pytest.raises(DriverError, match="başka bir VPN açık"):
        wg.start()
    assert phone.up  # kullanıcının VPN'ine dokunulmadı
    assert wg.guard.data.entries == []


def test_check_before_touching_the_device() -> None:
    adb = FakeAdb()
    with pytest.raises(DriverError, match="yalnızca emülatörde"):
        WireGuardTunnel.check(adb, is_emulator=False)
    with pytest.raises(DriverError, match="WireGuard uygulaması yok"):
        WireGuardTunnel.check(adb, is_emulator=True)
    adb.shell_handler = lambda argv: (
        done("package:/data/app/base.apk") if argv[:2] == ["pm", "path"] else None
    )
    WireGuardTunnel.check(adb, is_emulator=True)
