"""WireGuard tünelinin cihaz tarafı — TDD-2 §7.2, ADR 0032.

Resmî WireGuard istemcisi (`com.wireguard.android`) ve tünel yapılandırması cihaza bir kez elle eklenir
(`aegis net wireguard`). Her koşuda tüneli araç açar ve kapatır:

- Uygulama yeniden kurulunca uid'si değişir ama açık tünel eski uid'de kalır; bu yüzden tünel her kurulumdan
  sonra yeniden açılır.
- Açılan tünelin yalnızca hedef uygulamayı kapsadığı `dumpsys connectivity` ile doğrulanır: proxy'ye gelen her
  akış bu yüzden uygulamanın sayılabilir.
- VPN iznini araç vermez; kullanıcı tüneli ilk kez elle açarken verir.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aegis.core.clock import Clock
from aegis.core.errors import DriverError
from aegis.core.network import tunnel_name
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_state import VPN_CLIENT, DeviceStateGuard
from aegis.drivers.android.system_dialogs import VPN_CANCEL_ID, VPN_DIALOGS

MAIN_ACTIVITY = f"{VPN_CLIENT}/.activity.MainActivity"
SDK_SANDBOX_OFFSET = 10_000  # API 34: uygulamanın SDK korumalı alanı da tünele girer
UI_TIMEOUT_S = 10.0
UP_TIMEOUT_S = 20.0
SETTLE_S = 1.0
SETUP_HINT = "kurulum adımları: `aegis net wireguard --app <uygulama.apk>`"


@dataclass(frozen=True)
class VpnState:
    owner_uid: int | None
    uids: tuple[tuple[int, int], ...]

    def only(self, uid: int) -> bool:
        allowed = {uid, uid + SDK_SANDBOX_OFFSET}
        return self.covers(uid) and all({low, high} <= allowed and low == high for low, high in self.uids)

    def covers(self, uid: int) -> bool:
        return any(low <= uid <= high for low, high in self.uids)


def parse_vpn(dumpsys: str) -> VpnState | None:
    """`dumpsys connectivity` içindeki bağlı VPN; yoksa None."""
    for line in dumpsys.splitlines():
        if "NetworkAgentInfo" not in line or not re.search(r"Transports: \S*\bVPN\b", line):
            continue
        # API 34: "Uids: <{10303-10303, 20303-20303}>"; API 30, tek uygulamada: "Uid: 10173".
        uids = re.search(r"Uids: <([^>]*)>", line)
        single = re.search(r"\bUid: (\d+)", line)
        owner = re.search(r"OwnerUid: (\d+)", line)
        ranges = re.findall(r"(\d+)-(\d+)", uids[1]) if uids else [(single[1], single[1])] if single else []
        return VpnState(int(owner[1]) if owner else None, tuple((int(a), int(b)) for a, b in ranges))
    return None


class WireGuardTunnel:
    def __init__(
        self,
        adb: AdbClient,
        guard: DeviceStateGuard,
        clock: Clock,
        connect: Callable[[], Any],
        uid_of: Callable[[str], int],
        package: str,
    ) -> None:
        self.adb = adb
        self.guard = guard
        self.clock = clock
        self.package = package
        self.name = tunnel_name(package)
        self._connect = connect
        self._uid_of = uid_of

    @staticmethod
    def check(adb: AdbClient, is_emulator: bool) -> None:
        """Cihazda hiçbir şey değiştirilmeden önce çağrılır."""
        if not is_emulator:
            raise DriverError(
                "network.mode: wireguard yalnızca emülatörde çalışır (tünel bilgisayara 10.0.2.2 ile "
                "ulaşır); telefonda `system_proxy` kullanın"
            )
        if not adb.query("pm", "path", VPN_CLIENT, check=False).stdout.strip():
            raise DriverError(f"cihazda WireGuard uygulaması yok; {SETUP_HINT}")

    def start(self) -> None:
        """Tüneli (yeniden) açar; uygulama kurulduktan sonra ve başlatılmadan önce çağrılır."""
        uid = self._uid_of(self.package)
        active = self.state()
        if active is not None and active.owner_uid not in {None, self._uid_of(VPN_CLIENT)}:
            raise DriverError("cihazda başka bir VPN açık; kapatıp yeniden deneyin")
        self.guard.record_vpn()
        self.adb.shell("am", "force-stop", VPN_CLIENT)  # açık tüneli de kapatır
        self._dismiss_consent()
        self.adb.shell("am", "start", "-W", "-n", MAIN_ACTIVITY)
        self._bring_up(uid)
        self.adb.shell("input", "keyevent", "KEYCODE_HOME")

    def state(self) -> VpnState | None:
        return parse_vpn(self.adb.query("dumpsys", "connectivity", timeout_s=20).stdout)

    def _find_switch(self) -> Any:
        row = (
            f"//*[@resource-id='{VPN_CLIENT}:id/tunnel_list_item']"
            f"[.//*[@text='{self.name}']]//*[@resource-id='{VPN_CLIENT}:id/tunnel_switch']"
        )
        switch = self._connect().xpath(row)
        if not switch.wait(timeout=UI_TIMEOUT_S):
            raise DriverError(f"WireGuard uygulamasında `{self.name}` tüneli yok; {SETUP_HINT}")
        return switch

    def _dismiss_consent(self) -> bool:
        """VPN izin penceresi istemci durdurulunca kapanmaz, sonraki denemede onun üstünü örterdi. Geri tuşunu
        yok sayar; "İptal" ile kapatılır, çünkü izni kullanıcı verir."""
        seen = False
        for _ in range(3):
            if self._connect().app_current().get("package") != VPN_DIALOGS:
                break
            seen = True
            self._connect()(resourceId=f"android:id/{VPN_CANCEL_ID}").click_exists(timeout=2)
            self.clock.sleep(0.5)
        return seen

    def _bring_up(self, uid: int) -> None:
        """Anahtara körlemesine dokunulmaz: açıkken durdurulan istemci, yeniden başlayınca tüneli kendisi açar
        ve dokunuş onu kapatırdı (ölçüldü). Anahtar bir süre kapalı kalıyorsa dokunulur, tünel bir süre açık
        kalıyorsa açılmış sayılır."""
        switch = self._find_switch()
        deadline = self.clock.now() + UP_TIMEOUT_S
        up_since: float | None = None
        off_since: float | None = None
        while (now := self.clock.now()) < deadline:
            state = self.state()
            if state is not None and state.covers(uid):
                if not state.only(uid):
                    raise DriverError(
                        f"`{self.name}` tüneli başka uygulamaları da kapsıyor; yapılandırmayı "
                        f"yeniden ekleyin; {SETUP_HINT}"
                    )
                off_since = None
                up_since = now if up_since is None else up_since
                if now - up_since >= SETTLE_S:
                    return
            else:
                up_since = None
                if self._dismiss_consent():
                    raise DriverError(
                        "WireGuard'ın VPN izni verilmemiş: cihazda tüneli bir kez elle açıp izin verin, "
                        "sonra koşuyu yeniden başlatın"
                    )
                element = switch.get(timeout=UI_TIMEOUT_S)
                if element.attrib.get("checked") == "true":
                    off_since = None
                elif off_since is None:
                    off_since = now
                elif now - off_since >= SETTLE_S:
                    element.click()
                    off_since = None
            self.clock.sleep(0.3)
        raise DriverError(f"`{self.name}` tüneli açılmadı ya da {self.package} uygulamasını kapsamıyor")
