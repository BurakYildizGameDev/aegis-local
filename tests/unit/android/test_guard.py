from __future__ import annotations

import json
from pathlib import Path

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import AndroidInputConfig, AndroidSection
from aegis.core.errors import DriverError
from aegis.core.models import Action, ActionType, NetworkMode, NetworkSpec
from aegis.drivers.android.adb import CompletedCommand
from aegis.drivers.android.device_state import (
    DeviceStateGuard,
    prepare_device,
    route_to_proxy,
    unrestored_guard,
)
from aegis.drivers.android.input import AppTarget, InputPerformer

from .fakes import FakeAdb, FakeU2, done
from .test_input import screen


def make(tmp_path: Path, adb: FakeAdb) -> DeviceStateGuard:
    return DeviceStateGuard.create(
        adb, tmp_path / "device_state_guard.json", "run1", "emulator-5554", "2026-12-09T00:00Z"
    )


def test_set_and_restore_in_reverse_order(tmp_path: Path) -> None:
    adb = FakeAdb()
    adb.settings[("global", "window_animation_scale")] = "1.0"
    guard = make(tmp_path, adb)
    guard.set_setting("global", "window_animation_scale", "0")
    guard.set_setting("global", "http_proxy", "127.0.0.1:8080")  # özgün: null
    guard.add_reverse("tcp:8080 tcp:8080")
    guard.set_setting("global", "window_animation_scale", "0")  # aynı değer → yeni girdi yok
    assert adb.settings[("global", "http_proxy")] == "127.0.0.1:8080"
    assert adb.reverse == {"tcp:8080": "tcp:8080"}
    saved = json.loads(guard.path.read_text(encoding="utf-8"))
    assert [(e["seq"], e["kind"], e["original"]) for e in saved["entries"]] == [
        (1, "setting", "1.0"),
        (2, "setting", None),
        (3, "reverse", None),
    ]
    assert not guard.is_clean()
    adb.calls.clear()
    assert guard.restore_all() == []
    mutations = [c for c in adb.calls if c[0] == "reverse" or " put " in c[-1] or " delete " in c[-1]]
    assert mutations[0] == ("reverse", "--remove", "tcp:8080")  # ters sıra: son girdi ilk geri alınır
    assert adb.settings[("global", "window_animation_scale")] == "1.0"
    assert ("global", "http_proxy") not in adb.settings  # null'a döndü (":0" + delete)
    assert adb.reverse == {}
    assert guard.is_clean()
    assert json.loads(guard.path.read_text(encoding="utf-8"))["restored"] is True
    assert not unrestored_guard(guard.path)


def test_guard_written_before_change_and_crash_is_recoverable(tmp_path: Path) -> None:
    adb = FakeAdb()
    adb.settings[("system", "user_rotation")] = "1"

    def crash_on_put(args: tuple[str, ...]) -> Exception | None:
        return RuntimeError("araç çöktü") if args[0] == "shell" and "put" in args[1] else None

    adb.fail_on = crash_on_put
    guard = make(tmp_path, adb)
    with pytest.raises(RuntimeError):
        guard.set_setting("system", "user_rotation", "0")
    # Ayar uygulanmadı ama guard girdisi diskte: önce yazılmış olmalı
    assert unrestored_guard(guard.path)
    entries = json.loads(guard.path.read_text(encoding="utf-8"))["entries"]
    assert entries[0]["original"] == "1"
    adb.fail_on = None
    restored = DeviceStateGuard.load(adb, guard.path)
    assert restored.restore_all() == []
    assert adb.settings[("system", "user_rotation")] == "1"  # geri yükleme güvenli (zaten özgün değer)
    assert restored.is_clean()


def test_crash_after_change_then_doctor_restore(tmp_path: Path) -> None:
    adb = FakeAdb()
    guard = make(tmp_path, adb)
    prepare_device(guard, AndroidSection())
    assert adb.settings[("global", "animator_duration_scale")] == "0"
    assert adb.settings[("system", "screen_off_timeout")] == "1800000"
    # süreç burada "ölür"; yeni bir süreç dosyadan yükleyip geri alır
    fresh = DeviceStateGuard.load(adb, guard.path)
    assert adb.settings[("secure", "immersive_mode_confirmations")] == "confirmed"
    assert len(fresh.data.entries) == 8
    assert fresh.restore_all() == []
    assert adb.settings == {}  # hepsi özgünde tanımsızdı → silindi
    assert fresh.is_clean()


def test_prepare_without_animation_changes(tmp_path: Path) -> None:
    adb = FakeAdb()
    guard = make(tmp_path, adb)
    prepare_device(guard, AndroidSection(disable_animations=False))
    assert ("global", "window_animation_scale") not in adb.settings
    assert len(guard.data.entries) == 5


def test_restore_continues_after_errors(tmp_path: Path) -> None:
    adb = FakeAdb()
    adb.reverse["tcp:9000"] = "tcp:1234"
    guard = make(tmp_path, adb)
    guard.set_setting("global", "a", "1")
    guard.add_reverse("tcp:9000 tcp:9000")  # özgün eşleme vardı → geri konmalı
    guard.set_setting("global", "b", "2")

    def fail_b(args: tuple[str, ...]) -> Exception | None:
        return DriverError("cihaz reddetti") if args[0] == "shell" and "delete global b" in args[1] else None

    adb.fail_on = fail_b
    errors = guard.restore_all()
    assert [e.entry.key for e in errors] == ["b"]
    assert adb.reverse == {"tcp:9000": "tcp:1234"}
    assert ("global", "a") not in adb.settings
    assert not guard.data.restored
    assert unrestored_guard(guard.path)
    adb.fail_on = None
    assert guard.restore_all() == []  # yalnızca kalanlar
    assert guard.is_clean()


def test_is_clean_detects_drift(tmp_path: Path) -> None:
    adb = FakeAdb()
    guard = make(tmp_path, adb)
    guard.add_reverse("tcp:8080 tcp:8080")
    guard.restore_all()
    assert guard.is_clean()
    adb.reverse["tcp:8080"] = "tcp:8080"
    assert not guard.is_clean()


def test_unrestored_guard_edge_cases(tmp_path: Path) -> None:
    path = tmp_path / "g.json"
    assert not unrestored_guard(path)
    path.write_text("{", encoding="utf-8")
    assert unrestored_guard(path)
    path.write_text('{"entries": [], "restored": false}', encoding="utf-8")
    assert not unrestored_guard(path)  # hiçbir şey değişmemiş


def test_rotation_keys_tracked_even_when_already_at_test_value(tmp_path: Path) -> None:
    adb = FakeAdb()
    adb.settings[("system", "accelerometer_rotation")] = "0"
    adb.settings[("system", "user_rotation")] = "0"
    guard = make(tmp_path, adb)
    prepare_device(guard, AndroidSection(disable_animations=False))
    keys = [e.key for e in guard.data.entries]
    assert keys.count("accelerometer_rotation") == 1
    assert keys.count("user_rotation") == 1
    adb.settings[("system", "accelerometer_rotation")] = "1"  # koşu sırasında dışarıdan değişti
    assert not guard.is_clean()
    assert guard.restore_all() == []
    assert adb.settings[("system", "accelerometer_rotation")] == "0"
    assert guard.is_clean()


NETWORK = NetworkSpec(mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=8081)


def test_route_to_proxy_and_release_during_run(tmp_path: Path) -> None:
    """Proxy ölünce yalnızca ağ girdileri geri alınır; diğer hazırlık ayarları koşu sonuna kadar kalır."""
    adb = FakeAdb()
    adb.settings[("global", "http_proxy")] = "kurum.test:3128"
    adb.reverse = {"tcp:8081": "tcp:9999", "tcp:8000": "tcp:8000"}
    guard = make(tmp_path, adb)
    guard.set_setting("system", "user_rotation", "0")
    route_to_proxy(guard, NETWORK)
    assert adb.settings[("global", "http_proxy")] == "127.0.0.1:8081"
    assert adb.reverse["tcp:8081"] == "tcp:8081"

    assert guard.restore_network() == []
    assert adb.settings[("global", "http_proxy")] == "kurum.test:3128"  # kullanıcının kendi proxy'si
    assert adb.reverse == {"tcp:8081": "tcp:9999", "tcp:8000": "tcp:8000"}
    assert adb.settings[("system", "user_rotation")] == "0"
    assert unrestored_guard(guard.path)  # koşu sürüyor

    adb.calls.clear()
    assert guard.restore_all() == []
    assert not any("http_proxy" in str(call) for call in adb.calls)  # ikinci kez dokunulmaz
    assert guard.is_clean()


def test_reverses_are_reapplied_after_reconnect(tmp_path: Path) -> None:
    adb = FakeAdb()
    guard = make(tmp_path, adb)
    route_to_proxy(guard, NETWORK)
    adb.reverse.clear()  # adb sunucusu yeniden başladı
    guard.reapply_reverses()
    assert adb.reverse == {"tcp:8081": "tcp:8081"}
    assert len(guard.data.entries) == 2  # yeni guard girdisi yok
    assert guard.restore_all() == []
    adb.calls.clear()
    guard.reapply_reverses()
    assert adb.calls == []


def test_bluetooth_opened_for_the_app_is_closed_again(tmp_path: Path) -> None:
    adb = FakeAdb()
    guard = make(tmp_path, adb)
    guard.record_bluetooth()
    guard.record_bluetooth()  # ikinci istek yeni girdi yazmaz
    adb.settings[("global", "bluetooth_on")] = "1"
    assert not guard.is_clean()
    adb.calls.clear()
    assert guard.restore_all() == []
    assert ["svc bluetooth disable" in " ".join(c) for c in adb.calls].count(True) == 1
    adb.settings[("global", "bluetooth_on")] = "0"
    assert guard.is_clean()


class _Phone(FakeAdb):
    """Sistem temasını da tutan cihaz."""

    def __init__(self, night: str = "no") -> None:
        super().__init__()
        self.night = night
        self.shell_handler = self._uimode

    def _uimode(self, argv: list[str]) -> CompletedCommand | None:
        if argv[:3] != ["cmd", "uimode", "night"]:
            return None
        if len(argv) > 3:
            self.night = argv[3]
        return done(f"Night mode: {self.night}\n")


@pytest.mark.parametrize(("original", "changed"), [("no", "yes"), ("yes", "no"), ("auto", "yes")])
def test_theme_is_changed_and_put_back(tmp_path: Path, original: str, changed: str) -> None:
    adb = _Phone(original)
    guard = make(tmp_path, adb)
    for _ in range(2):
        assert guard.change_setting("theme", restore=False) == changed == adb.night
        assert guard.change_setting("theme", restore=True) == original == adb.night
    assert len(guard.data.entries) == 1  # özgün değer bir kez kaydedilir
    guard.change_setting("theme", restore=False)  # araç burada kapandı
    assert not guard.is_clean()
    assert DeviceStateGuard.load(adb, guard.path).restore_all() == []
    assert adb.night == original
    assert guard.is_clean()


@pytest.mark.parametrize(("original", "changed"), [(None, "1.3"), ("1.15", "1.3"), ("1.3", "1.0")])
def test_font_size_is_changed_and_put_back(tmp_path: Path, original: str | None, changed: str) -> None:
    adb = FakeAdb()
    key = ("system", "font_scale")
    if original:
        adb.settings[key] = original
    guard = make(tmp_path, adb)
    for _ in range(2):
        guard.change_setting("font_size", restore=False)
        assert adb.settings[key] == changed
        guard.change_setting("font_size", restore=True)
        assert adb.settings[key] == (original or "1.0")
    assert guard.restore_all() == []
    assert adb.settings.get(key) == original


def test_unreadable_theme_is_left_alone(tmp_path: Path) -> None:
    adb = FakeAdb()
    guard = make(tmp_path, adb)
    with pytest.raises(DriverError):
        guard.change_setting("theme", restore=False)
    assert guard.data.entries == []
    assert not any("night yes" in c[-1] for c in adb.calls)


def test_half_done_setting_is_undone_before_launch(tmp_path: Path) -> None:
    adb = _Phone()
    performer = InputPerformer(
        FakeU2(),
        adb,
        FakeClock(),
        AndroidInputConfig(),
        AppTarget("p", ".Main"),
        (1080, 2400),
        guard=make(tmp_path, adb),
    )
    performer.restore_settings()  # değişen ayar yoksa komut gitmez
    assert not adb.calls
    result = performer.perform(
        Action(
            action_id="A",
            type=ActionType.SYSTEM,
            params={"command": "change_setting", "setting": "theme", "restore": False},
            origin="stress",
        ),
        screen(),
    )
    assert result.ok
    assert adb.night == "yes"
    performer.restore_settings()
    assert adb.night == "no"
    assert performer.changed_settings == set()
