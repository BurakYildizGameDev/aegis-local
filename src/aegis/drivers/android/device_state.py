"""Cihaz hazırlığı ve guard — TDD-2 §6.3, altın kural K5.

Her ayar değiştirilmeden ÖNCE mevcut değer okunur ve `device_state_guard.json`'a yazılır (fsync).
Araç tam ayarı değiştirirken çökse bile geri alma bilgisi diskte vardır. Teardown ve
`aegis doctor --restore` girdileri ters sırayla geri yükler.

Projede `settings put` geçen TEK modül budur (kırmızı çizgi testi denetler).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aegis.core.config import AndroidSection
from aegis.core.errors import DriverError
from aegis.core.models import NetworkSpec
from aegis.drivers.android.adb import AdbClient

GUARD_VERSION = 1
CA_MOUNT = "/mnt/aegis_ca"  # bellekte (tmpfs): sistem CA'larının proxy CA'sı eklenmiş kopyası (ADR 0031)
VPN_CLIENT = "com.wireguard.android"
FONT_LARGE = "1.3"  # Android 13 ve öncesinde ayarlar ekranının sunduğu en büyük yazı
FONT_NORMAL = "1.0"
NULL = "null"  # `settings get` tanımsız anahtar için bunu döndürür
Namespace = Literal["global", "system", "secure"]


class GuardEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seq: int
    kind: Literal["setting", "reverse", "ca_mount", "vpn", "file", "bluetooth", "night_mode"]
    namespace: Namespace | None = None
    key: str | None = None
    spec: str | None = None  # reverse: "tcp:8080 tcp:8080"
    original: str | None  # None = yoktu (setting: null, reverse: kayıt yoktu)
    applied: str | None = None
    restored: bool = False


class GuardFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = GUARD_VERSION
    run_id: str
    serial: str
    created_at: str
    entries: list[GuardEntry] = Field(default_factory=list)
    restored: bool = False


@dataclass(frozen=True)
class RestoreError:
    entry: GuardEntry
    error: str


class DeviceStateGuard:
    def __init__(self, adb: AdbClient, path: Path, data: GuardFile) -> None:
        self.adb = adb
        self.path = path
        self.data = data

    @classmethod
    def create(
        cls, adb: AdbClient, path: Path, run_id: str, serial: str, created_at: str
    ) -> DeviceStateGuard:
        guard = cls(adb, path, GuardFile(run_id=run_id, serial=serial, created_at=created_at))
        guard._save()
        return guard

    @classmethod
    def load(cls, adb: AdbClient, path: Path) -> DeviceStateGuard:
        data = GuardFile.model_validate_json(path.read_text(encoding="utf-8"))
        return cls(adb.for_serial(data.serial), path, data)

    # ------------------------------------------------------------ değişiklik
    def get_setting(self, namespace: Namespace, key: str) -> str | None:
        value = self.adb.query("settings", "get", namespace, key).stdout.strip()
        return None if value in {NULL, ""} else value

    def set_setting(self, namespace: Namespace, key: str, value: str) -> None:
        original = self.get_setting(namespace, key)
        if original == value:
            return  # değişiklik yok → guard girdisi de yok
        self._record(
            GuardEntry(
                seq=self._next_seq(),
                kind="setting",
                namespace=namespace,
                key=key,
                original=original,
                applied=value,
            )
        )
        self.adb.shell("settings", "put", namespace, key, value)

    def track_setting(self, namespace: Namespace, key: str, applied: str) -> None:
        """Değişikliği başka bir araç yapacaksa (ör. uiautomator2'nin `ime set`'i): özgün değer ÖNCE
        guard'a yazılır, geri yükleme yine `settings put` ile olur. Aynı anahtar bir kez kaydedilir."""
        if any(e.kind == "setting" and e.namespace == namespace and e.key == key for e in self.data.entries):
            return
        original = self.get_setting(namespace, key)
        self._record(
            GuardEntry(
                seq=self._next_seq(),
                kind="setting",
                namespace=namespace,
                key=key,
                original=original,
                applied=applied,
            )
        )

    def add_reverse(self, spec: str) -> None:
        """`adb reverse <yerel> <uzak>`; ör. "tcp:8080 tcp:8080"."""
        local, remote = spec.split()
        original = self.reverse_list().get(local)
        if original == remote:
            return
        self._record(
            GuardEntry(seq=self._next_seq(), kind="reverse", spec=spec, original=original, applied=remote)
        )
        self.adb.run("reverse", local, remote)

    def record_ca_mount(self) -> None:
        """Bellekteki CA kopyası kurulmadan ÖNCE çağrılır. Önceki koşudan kalan varsa kaldırılır."""
        if self._ca_mounted():
            self._remove_ca_mount()
        self._record(GuardEntry(seq=self._next_seq(), kind="ca_mount", key=CA_MOUNT, original=None))

    def record_vpn(self) -> None:
        """Tünel açılmadan ÖNCE çağrılır; yeniden açmada ikinci girdi yazılmaz."""
        if not any(e.kind == "vpn" and not e.restored for e in self.data.entries):
            self._record(GuardEntry(seq=self._next_seq(), kind="vpn", key=VPN_CLIENT, original=None))

    def record_bluetooth(self) -> None:
        """Bluetooth açma isteği onaylanmadan ÖNCE çağrılır (istek yalnız kapalıyken çıkar)."""
        if not any(e.kind == "bluetooth" and not e.restored for e in self.data.entries):
            self._record(GuardEntry(seq=self._next_seq(), kind="bluetooth", original="0", applied="1"))

    def night_mode(self) -> str:
        """Sistem teması: `yes`, `no`, `auto`, `custom_schedule`…"""
        out = self.adb.query("cmd", "uimode", "night", check=False).stdout
        mode = out.partition("Night mode:")[2].split()
        if not mode or mode[0] == "unknown":
            raise DriverError(f"sistem teması okunamadı: {out.strip()[:100]}")
        return mode[0]

    def change_setting(self, setting: str, restore: bool) -> str:
        """(ADR 0093) `theme` ya da `font_size` ayarını koşu sırasında değiştirir ya da geri alır.
        Özgün değer ilk değişiklikten önce bir kez kaydedilir; teardown her durumda geri yükler."""
        if setting == "theme":
            entry = next((e for e in self.data.entries if e.kind == "night_mode"), None)
            if entry is None:
                original = self.night_mode()
                applied = "no" if original == "yes" else "yes"
                entry = GuardEntry(
                    seq=self._next_seq(), kind="night_mode", original=original, applied=applied
                )
                self._record(entry)
            value = str(entry.original if restore else entry.applied)
            self.adb.shell("cmd", "uimode", "night", value)
            return value
        if setting != "font_size":
            raise DriverError(f"bilinmeyen ayar: {setting}")
        original_scale = self.get_setting("system", "font_scale")
        large = FONT_NORMAL if original_scale == FONT_LARGE else FONT_LARGE
        self.track_setting("system", "font_scale", large)
        entry = next(e for e in self.data.entries if e.kind == "setting" and e.key == "font_scale")
        value = str((entry.original or FONT_NORMAL) if restore else entry.applied)
        self.adb.shell("settings", "put", "system", "font_scale", value)
        return value

    def record_file(self, remote: str) -> None:
        """Dosya cihaza konmadan ÖNCE çağrılır; koşu bitince silinir."""
        self._record(GuardEntry(seq=self._next_seq(), kind="file", key=remote, original=None))

    def stop_ca_watcher(self) -> None:
        """Cihazdaki izleyici, onu başlatan adb bağlantısı kapanınca ölmüyor: kimliği dosyadan okunur."""
        script = f'p=$(cat {CA_MOUNT}/watcher.pid 2>/dev/null) && {{ pkill -P "$p"; kill "$p"; }}'
        self.adb.shell("su", "0", "sh", "-c", script, check=False)

    def _remove_ca_mount(self) -> None:
        self.stop_ca_watcher()
        self.adb.shell("su", "0", "sh", "-c", f"umount -l {CA_MOUNT}; rmdir {CA_MOUNT}", check=False)
        if self._ca_mounted():
            raise DriverError(f"{CA_MOUNT} kaldırılamadı; cihazı yeniden başlatmak temizler")

    def _ca_mounted(self) -> bool:
        out = self.adb.shell("su", "0", "sh", "-c", f"[ -e {CA_MOUNT} ] && echo var", check=False).stdout
        return out.strip() == "var"

    def reapply_reverses(self) -> None:
        """Cihaz bağlantısı yenilenince `adb reverse` kayıtları silinir; geri yüklenmemiş olanlar yeniden
        kurulur (özgün değerler guard'da zaten kayıtlı)."""
        for entry in self.data.entries:
            if entry.kind == "reverse" and not entry.restored and entry.spec is not None:
                self.adb.run("reverse", *entry.spec.split())

    def reverse_list(self) -> dict[str, str]:
        """`adb reverse --list` → {yerel: uzak}."""
        out = self.adb.run("reverse", "--list", check=False).stdout
        mapping: dict[str, str] = {}
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 3:
                mapping[parts[-2]] = parts[-1]
        return mapping

    # ------------------------------------------------------------ geri yükleme
    def restore_all(self) -> list[RestoreError]:
        """Girdileri ters sırayla geri yükler; hata olsa da devam eder ve hataları döndürür."""
        errors = self._restore_entries(lambda entry: True)
        self.data.restored = not errors
        self._save()
        return errors

    def restore_network(self) -> list[RestoreError]:
        """Yalnızca proxy ayarını ve `adb reverse` kayıtlarını geri alır (koşu sürerken)."""
        return self._restore_entries(
            lambda entry: entry.kind in {"reverse", "vpn"} or entry.key == "http_proxy"
        )

    def _restore_entries(self, wanted: Callable[[GuardEntry], bool]) -> list[RestoreError]:
        errors: list[RestoreError] = []
        for entry in reversed(self.data.entries):
            if entry.restored or not wanted(entry):
                continue
            try:
                self._restore(entry)
            except DriverError as exc:
                errors.append(RestoreError(entry, str(exc)))
                continue
            entry.restored = True
            self._save()
        return errors

    def _restore(self, entry: GuardEntry) -> None:
        if entry.kind == "setting":
            assert entry.namespace is not None
            assert entry.key is not None
            if entry.original is not None:
                self.adb.shell("settings", "put", entry.namespace, entry.key, entry.original)
            elif entry.key == "http_proxy":
                # Silmek çalışan süreçlerdeki proxy'yi temizlemiyor; ":0" Android'in "proxy yok" değeri.
                self.adb.shell("settings", "put", entry.namespace, entry.key, ":0")
                self.adb.shell("settings", "delete", entry.namespace, entry.key)
            else:
                self.adb.shell("settings", "delete", entry.namespace, entry.key)
        elif entry.kind == "ca_mount":
            if self._ca_mounted():  # cihaz yeniden başladıysa zaten yoktur
                self._remove_ca_mount()
        elif entry.kind == "vpn":
            self.adb.shell("am", "force-stop", VPN_CLIENT)  # tüneli de kapatır
        elif entry.kind == "bluetooth":
            self.adb.shell("svc", "bluetooth", "disable")
        elif entry.kind == "night_mode":
            self.adb.shell("cmd", "uimode", "night", str(entry.original))
        elif entry.kind == "file":
            assert entry.key is not None
            self.adb.shell("rm", "-f", entry.key)
        else:
            assert entry.spec is not None
            local = entry.spec.split()[0]
            if entry.original is None:
                self.adb.run("reverse", "--remove", local)
            else:
                self.adb.run("reverse", local, entry.original)

    def is_clean(self) -> bool:
        """Guard'daki her ayar özgün değerinde mi?"""
        reverse = self.reverse_list() if any(e.kind == "reverse" for e in self.data.entries) else {}
        for entry in self.data.entries:
            if entry.kind == "setting":
                assert entry.namespace is not None
                assert entry.key is not None
                current = self.get_setting(entry.namespace, entry.key)
                if entry.key == "http_proxy" and entry.original is None and current == ":0":
                    current = None
                if current != entry.original:
                    return False
            elif entry.kind == "ca_mount":
                if self._ca_mounted():
                    return False
            elif entry.kind == "vpn":
                if self.adb.query("pidof", VPN_CLIENT, check=False).stdout.strip():
                    return False
            elif entry.kind == "bluetooth":
                if self.get_setting("global", "bluetooth_on") == "1":
                    return False
            elif entry.kind == "night_mode":
                if self.night_mode() != entry.original:
                    return False
            elif entry.kind == "file":
                assert entry.key is not None
                if self.adb.query("ls", entry.key, check=False).stdout.strip() == entry.key:
                    return False
            else:
                assert entry.spec is not None
                if reverse.get(entry.spec.split()[0]) != entry.original:
                    return False
        return True

    # ------------------------------------------------------------ dosya
    def _next_seq(self) -> int:
        return len(self.data.entries) + 1

    def _record(self, entry: GuardEntry) -> None:
        self.data.entries.append(entry)
        self.data.restored = False
        self._save()  # DEĞİŞİKLİKTEN ÖNCE diske

    def _save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(self.data.model_dump_json(indent=2) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)


# ---------------------------------------------------------------- cihaz hazırlığı
PREPARE_SETTINGS: tuple[tuple[Namespace, str, str], ...] = (
    ("system", "screen_off_timeout", "1800000"),
    ("global", "stay_on_while_plugged_in", "7"),
    ("system", "accelerometer_rotation", "0"),
    ("system", "user_rotation", "0"),
    # Tam ekran uygulamada (oyun) sistemin "tam ekrandasınız" penceresi üstte kalıp odağı alıyordu
    # (ölçüldü: API 33, 34 ve 36; koşu 51643618839). Ayar silinince pencere geri gelir.
    ("secure", "immersive_mode_confirmations", "confirmed"),
)
ANIMATION_SETTINGS: tuple[tuple[Namespace, str, str], ...] = (
    ("global", "window_animation_scale", "0"),
    ("global", "transition_animation_scale", "0"),
    ("global", "animator_duration_scale", "0"),
)


# Koşu sırasında araç dışında da değişebilen anahtarlar (u2 set_orientation, sistem): değer zaten
# test değerinde olsa bile özgün hâli koşu başında kaydedilir; teardown tam başlangıç hâline döner.
ALWAYS_TRACKED: frozenset[tuple[str, str]] = frozenset(
    {("system", "accelerometer_rotation"), ("system", "user_rotation")}
)


def prepare_device(guard: DeviceStateGuard, cfg: AndroidSection) -> list[dict[str, Any]]:
    """TDD-2 §6.3 tablosu: animasyonlar, ekran zaman aşımı, açık kalma, döndürme kilidi, tam ekran
    bilgi penceresi."""
    settings = (*(ANIMATION_SETTINGS if cfg.disable_animations else ()), *PREPARE_SETTINGS)
    for namespace, key, value in settings:
        if (namespace, key) in ALWAYS_TRACKED and guard.get_setting(namespace, key) == value:
            guard.track_setting(namespace, key, value)  # zaten test değerinde: yine de özgünü kaydet
            continue
        guard.set_setting(namespace, key, value)
    return [e.model_dump() for e in guard.data.entries]


def route_to_proxy(guard: DeviceStateGuard, network: NetworkSpec) -> None:
    """`system_proxy` (TDD-2 §7.2): cihazdaki port `adb reverse` ile bilgisayardaki proxy'ye bağlanır, sonra
    küresel HTTP proxy ayarlanır. Ayar çalışan süreçlere de yayınlanır."""
    port = network.proxy_port
    guard.add_reverse(f"tcp:{port} tcp:{port}")
    guard.set_setting("global", "http_proxy", f"{network.proxy_host}:{port}")


def unrestored_guard(path: Path) -> bool:
    """Önceki koşunun guard'ı geri yüklenmemiş mi (preflight blocker)?"""
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True
    return isinstance(data, dict) and bool(data.get("entries")) and not data.get("restored", False)
