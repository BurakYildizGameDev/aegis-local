"""Windows depolama ve kayıt defteri gizlilik taraması birim testleri (ADR 0044 §3)."""

from __future__ import annotations

import os
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from aegis.core.canary import StorageScan
from aegis.core.clock import Clock, FakeClock
from aegis.core.config import RunConfig, WindowsSection
from aegis.core.errors import DriverError
from aegis.core.events import RunEvent
from aegis.core.models import Action, Capability
from aegis.drivers.windows import process, win32
from aegis.drivers.windows.driver import WindowsDriver
from aegis.drivers.windows.process import LaunchPlan
from aegis.drivers.windows.storage import (
    MASK,
    REG_BINARY,
    REG_EXPAND_SZ,
    REG_MULTI_SZ,
    REG_SZ,
    ScanLimits,
    ScanRoot,
    WinRegReadOnlyBackend,
    build_scan_roots,
    expand_registry_keys,
    scan_files,
    scan_registry,
    shorten_path,
)
from aegis.engine.canary import CanaryFactory, CanaryRegistry
from aegis.oracles.base import CanaryLookup
from aegis.oracles.storage_plaintext import RULE_PASSWORD, StoragePlaintextOracle

CANARY_PWD = "Agc!a1b2c3-0001-k9"
CANARY_EMAIL = "AGC-a1b2c3-0002-m4"


class FakeRegistryBackend:
    """Yalnızca okuma yapan bellek içi sahte HKCU arka ucu."""

    def __init__(
        self,
        values: dict[str, list[tuple[str, Any, int]]] | None = None,
        subkeys: dict[str, list[str]] | None = None,
        fail_keys: set[str] | None = None,
    ) -> None:
        self._values = {k.casefold(): list(v) for k, v in (values or {}).items()}
        self._subkeys = {k.casefold(): list(v) for k, v in (subkeys or {}).items()}
        self._fail_keys = {k.casefold() for k in (fail_keys or set())}

    def enum_subkeys(self, path: str) -> Sequence[str]:
        folded = path.casefold()
        if folded in self._fail_keys:
            raise PermissionError("erişim reddedildi")
        return self._subkeys.get(folded, [])

    def enum_values(self, path: str) -> Sequence[tuple[str, Any, int]]:
        folded = path.casefold()
        if folded in self._fail_keys:
            raise PermissionError("erişim reddedildi")
        return self._values.get(folded, [])


class _FakeOracleContext:
    def __init__(self, registry: CanaryRegistry) -> None:
        self._config = RunConfig()
        self._clock = FakeClock()
        self._registry = registry

    @property
    def config(self) -> RunConfig:
        return self._config

    @property
    def clock(self) -> Clock:
        return self._clock

    @property
    def app_id(self) -> str | None:
        return "AegisTargetWin"

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]:
        del kinds, window_s
        return []

    def recent_actions(self, n: int) -> list[Action]:
        del n
        return []

    def canary_registry(self) -> CanaryLookup:
        return self._registry


def test_windows_config_privacy_defaults() -> None:
    cfg = WindowsSection()
    assert cfg.privacy_scan_paths == [
        r"%APPDATA%\{app}",
        r"%LOCALAPPDATA%\{app}",
        r"%USERPROFILE%\AppData\LocalLow\{app}",
        r"%PROGRAMDATA%\{app}",
    ]
    assert cfg.privacy_registry_keys == [r"Software\{app}"]


def test_scan_files_utf8_utf16le_masking_and_env_prefix(tmp_path: Path) -> None:
    appdata = tmp_path / "roaming"
    app_dir = appdata / "AegisTargetWin"
    app_dir.mkdir(parents=True)

    # UTF-8 düz metin (aynı satırda iki kez geçse de alıntıda değer sızmamalı)
    draft = app_dir / "login_draft.json"
    draft.write_text(
        f'{{"password": "{CANARY_PWD}", "confirm": "{CANARY_PWD}"}}\n',
        encoding="utf-8",
    )

    # UTF-16LE (BOM'lu ve tek bayt kayık ikili içerik içinde)
    wide = app_dir / "settings.dat"
    wide.write_bytes(b"\x01" + f"email={CANARY_EMAIL}".encode("utf-16-le") + b"\x00\x00")

    # Çökme dökümü taranmamalı (ADR 0044 §3)
    dump = app_dir / "crash.dmp"
    dump.write_text(f"memory {CANARY_PWD}", encoding="utf-8")

    # DPAPI benzeri rastgele baytlar → eşleşme yok (negatif kontrol)
    secure = app_dir / "secure.bin"
    secure.write_bytes(random.Random(42).randbytes(2048))

    env = {"APPDATA": str(appdata)}
    roots = build_scan_roots([r"%APPDATA%\{app}"], "AegisTargetWin", env=env, include_temp=False)
    res = scan_files(roots, (CANARY_PWD, CANARY_EMAIL), env=env)

    assert res.supported is True
    assert res.files_scanned == 3  # login_draft.json, secure.bin, settings.dat (.dmp atlanır)
    assert res.error is None
    by_value = {h.value: h for h in res.hits}
    assert set(by_value) == {CANARY_PWD, CANARY_EMAIL}

    pwd_hit = by_value[CANARY_PWD]
    assert pwd_hit.store == "files"
    assert pwd_hit.path == r"%APPDATA%\AegisTargetWin\login_draft.json"
    assert MASK in pwd_hit.excerpt
    assert CANARY_PWD not in pwd_hit.excerpt

    email_hit = by_value[CANARY_EMAIL]
    assert email_hit.store == "files"
    assert email_hit.path == r"%APPDATA%\AegisTargetWin\settings.dat"
    assert MASK in email_hit.excerpt
    assert CANARY_EMAIL not in email_hit.excerpt
    assert "email=" in email_hit.excerpt


def test_scan_files_dpapi_like_random_bytes_produce_no_hit(tmp_path: Path) -> None:
    app_dir = tmp_path / "AegisTargetWin"
    app_dir.mkdir()
    (app_dir / "secure.bin").write_bytes(random.Random(1337).randbytes(4096))

    res = scan_files([ScanRoot(app_dir, r"%APPDATA%\AegisTargetWin")], (CANARY_PWD, CANARY_EMAIL))
    assert res.files_scanned == 1
    assert res.hits == ()
    assert res.skipped == ()


def test_scan_files_size_total_and_count_limits_record_skipped(tmp_path: Path) -> None:
    root = tmp_path / "app"
    root.mkdir()
    (root / "a_small.txt").write_text(f"ok={CANARY_PWD}", encoding="utf-8")
    (root / "b_huge.txt").write_bytes(b"x" * 200)
    (root / "c_mid.txt").write_bytes(b"y" * 60)
    (root / "d_mid.txt").write_bytes(b"z" * 60)

    # Dosya boyutu sınırı + toplam boyut sınırı
    res_size = scan_files(
        [ScanRoot(root, r"%LOCALAPPDATA%\Demo")],
        (CANARY_PWD,),
        limits=ScanLimits(max_file_bytes=100, max_total_bytes=90, max_files=50),
    )
    assert len(res_size.hits) == 1
    assert any("b_huge.txt" in s for s in res_size.skipped)
    assert any("d_mid.txt" in s for s in res_size.skipped)
    assert res_size.bytes_scanned <= 90

    # Dosya sayısı sınırı
    res_count = scan_files(
        [ScanRoot(root, r"%LOCALAPPDATA%\Demo")],
        (CANARY_PWD,),
        limits=ScanLimits(max_file_bytes=1024, max_total_bytes=10240, max_files=2),
    )
    assert res_count.files_scanned == 2
    assert any("dosya sayısı sınırı" in s for s in res_count.skipped)


def test_scan_files_skips_junction_and_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "app"
    root.mkdir()
    (root / "normal.txt").write_text("temiz", encoding="utf-8")

    junc_dir = root / "junction_dir"
    junc_dir.mkdir()
    (junc_dir / "leak.txt").write_text(CANARY_PWD, encoding="utf-8")

    sym_file = root / "symlink.txt"
    sym_file.write_text(CANARY_EMAIL, encoding="utf-8")

    junc_root = tmp_path / "root_junction"
    junc_root.mkdir()
    (junc_root / "secret.txt").write_text(CANARY_PWD, encoding="utf-8")

    orig_islink = os.path.islink

    def fake_is_junction(path: Path) -> bool:
        return Path(path) in {junc_dir, junc_root}

    def fake_islink(path: Any) -> bool:
        return Path(path) == sym_file or orig_islink(path)

    monkeypatch.setattr(process, "is_junction", fake_is_junction)
    monkeypatch.setattr(os.path, "islink", fake_islink)

    res = scan_files(
        [
            ScanRoot(root, r"%APPDATA%\Demo"),
            ScanRoot(junc_root, r"%LOCALAPPDATA%\Demo"),
        ],
        (CANARY_PWD, CANARY_EMAIL),
    )
    assert res.hits == ()
    assert res.files_scanned == 1
    assert any("junction_dir" in s for s in res.skipped)
    assert any("symlink.txt" in s for s in res.skipped)
    assert any(r"%LOCALAPPDATA%\Demo" in s for s in res.skipped)


def test_scan_files_temp_ignores_old_files_and_scans_new_files(tmp_path: Path) -> None:
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    old_file = temp_dir / "old_draft.tmp"
    old_file.write_text(CANARY_PWD, encoding="utf-8")
    os.utime(old_file, (1_700_000_000.0, 1_700_000_000.0))

    new_file = temp_dir / "new_draft.tmp"
    new_file.write_text(f"token={CANARY_EMAIL}", encoding="utf-8")
    os.utime(new_file, (1_700_001_000.0, 1_700_001_000.0))

    res = scan_files(
        [ScanRoot(temp_dir, "%TEMP%", only_since=True)],
        (CANARY_PWD, CANARY_EMAIL),
        since=1_700_000_500.0,
    )
    assert res.files_scanned == 1
    assert len(res.hits) == 1
    assert res.hits[0].value == CANARY_EMAIL
    assert res.hits[0].path == r"%TEMP%\new_draft.tmp"
    assert res.skipped == ()


def test_scan_files_temp_skips_excluded_run_dir(tmp_path: Path) -> None:
    temp_dir = tmp_path / "temp"
    run_dir = temp_dir / "aegis-run"
    (run_dir / "evidence").mkdir(parents=True)
    (run_dir / "events.jsonl").write_text(f'{{"payload": "{CANARY_PWD}"}}', encoding="utf-8")
    (run_dir / "evidence" / "log.txt").write_text(CANARY_PWD, encoding="utf-8")
    (temp_dir / "app_draft.tmp").write_text(CANARY_PWD, encoding="utf-8")

    res = scan_files(
        [ScanRoot(temp_dir, "%TEMP%", only_since=True)],
        (CANARY_PWD,),
        since=0.0,
        exclude_dirs=(run_dir,),
    )
    assert [h.path for h in res.hits] == [r"%TEMP%\app_draft.tmp"]
    assert res.files_scanned == 1
    assert res.skipped == ()


def test_scan_registry_types_subkeys_and_errors() -> None:
    backend = FakeRegistryBackend(
        values={
            r"Software\AegisTargetWin": [
                ("LastPassword", CANARY_PWD, REG_SZ),
                ("ExpandPath", f"user={CANARY_EMAIL}", REG_EXPAND_SZ),
                ("Count", 42, 4),  # REG_DWORD → taranmaz
            ],
            r"Software\AegisTargetWin\Profiles": [
                ("History", ["ilk", f"eski={CANARY_PWD}", "son"], REG_MULTI_SZ),
                ("BinUtf8", f"blob:{CANARY_EMAIL}".encode(), REG_BINARY),
                ("BinUtf16", f"wide:{CANARY_PWD}".encode("utf-16-le"), REG_BINARY),
                ("EmptyBin", None, REG_BINARY),
            ],
        },
        subkeys={
            r"Software\AegisTargetWin": ["Profiles", "Locked"],
        },
        fail_keys={r"Software\AegisTargetWin\Locked"},
    )

    res = scan_registry(backend, [r"Software\AegisTargetWin"], (CANARY_PWD, CANARY_EMAIL))
    assert res.keys_scanned == 2
    assert any("Locked" in s for s in res.skipped)

    found = {(h.path, h.location, h.value, h.store) for h in res.hits}
    assert (r"HKCU\Software\AegisTargetWin", "LastPassword", CANARY_PWD, "registry") in found
    assert (r"HKCU\Software\AegisTargetWin", "ExpandPath", CANARY_EMAIL, "registry") in found
    assert (r"HKCU\Software\AegisTargetWin\Profiles", "History", CANARY_PWD, "registry") in found
    assert (r"HKCU\Software\AegisTargetWin\Profiles", "BinUtf8", CANARY_EMAIL, "registry") in found
    assert (r"HKCU\Software\AegisTargetWin\Profiles", "BinUtf16", CANARY_PWD, "registry") in found
    assert all(MASK in h.excerpt and h.value not in h.excerpt for h in res.hits)


def test_winreg_readonly_backend_requires_windows_and_uses_key_read(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = WinRegReadOnlyBackend()
    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    with pytest.raises(DriverError):
        backend.enum_values(r"Software\Demo")

    opened: list[tuple[Any, str, int, int]] = []

    class _FakeKey:
        def __enter__(self) -> _FakeKey:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

    class _FakeWinReg:
        HKEY_CURRENT_USER = 0x80000001
        KEY_READ = 0x20019

        def OpenKey(self, root: Any, path: str, reserved: int, access: int) -> _FakeKey:
            opened.append((root, path, reserved, access))
            return _FakeKey()

        def EnumKey(self, key: Any, index: int) -> str:
            del key
            if index == 0:
                return "Sub"
            raise OSError("no more items")

        def EnumValue(self, key: Any, index: int) -> tuple[str, Any, int]:
            del key
            if index == 0:
                return ("LastPassword", CANARY_PWD, REG_SZ)
            raise OSError("no more items")

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(backend, "_winreg", staticmethod(lambda: _FakeWinReg()))
    assert backend.enum_subkeys(r"Software\Demo") == ["Sub"]
    assert backend.enum_values(r"Software\Demo") == [("LastPassword", CANARY_PWD, REG_SZ)]
    assert all(access == _FakeWinReg.KEY_READ for _, _, _, access in opened)


def test_storage_plaintext_oracle_reports_registry_password_finding() -> None:
    registry = CanaryRegistry(CanaryFactory("abc123"))
    pwd_canary = registry.issue("password")

    backend = FakeRegistryBackend(values={r"Software\AegisTargetWin": [("LastPassword", pwd_canary, REG_SZ)]})
    reg_res = scan_registry(backend, [r"Software\AegisTargetWin"], (pwd_canary,))
    scan = StorageScan(supported=True, hits=reg_res.hits)

    event = RunEvent(
        seq=10,
        ts=5.0,
        kind="storage_scan",
        data={"trigger": "final", "scan": scan.model_dump(mode="json")},
    )
    oracle = StoragePlaintextOracle()
    candidates = oracle.on_event(_FakeOracleContext(registry), event)

    assert len(candidates) == 1
    cand = candidates[0]
    assert cand.rule_id == RULE_PASSWORD
    assert "kayıt defteri" in cand.title
    assert r"HKCU\Software\AegisTargetWin" in cand.title
    assert cand.fingerprint_key == "PRIV-STORE-001|registry|password"
    assert cand.extra["channel"] == "registry"
    assert cand.extra["location"] == "LastPassword"
    assert "LastPassword" in cand.description
    assert pwd_canary in cand.description  # canary kimliği raporda görünür
    assert MASK in cand.description


def test_windows_driver_scan_storage_end_to_end_and_error_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    appdata = tmp_path / "roaming"
    localappdata = tmp_path / "local"
    userprofile = tmp_path / "user"
    programdata = tmp_path / "progdata"
    temp_dir = tmp_path / "temp"
    run_dir = tmp_path / "run"
    portable_copy = run_dir / "work" / "app"

    (appdata / "AegisTargetWin").mkdir(parents=True)
    (appdata / "AegisTargetWin" / "login_draft.json").write_text(
        f'{{"pwd": "{CANARY_PWD}"}}', encoding="utf-8"
    )
    portable_copy.mkdir(parents=True)
    (portable_copy / "portable_note.txt").write_text(f"mail={CANARY_EMAIL}", encoding="utf-8")
    # Uygulamanın kendi ikilisi kopyalandığında mtime korunur: sabit metin içerse de taranmaz.
    shipped = portable_copy / "AegisTargetWin.dll"
    shipped.write_bytes(CANARY_PWD.encode("utf-16-le"))
    os.utime(shipped, (1_700_000_000.0, 1_700_000_000.0))
    temp_dir.mkdir(parents=True)
    old_tmp = temp_dir / "before.tmp"
    old_tmp.write_text(CANARY_PWD, encoding="utf-8")
    os.utime(old_tmp, (1_700_000_000.0, 1_700_000_000.0))
    new_tmp = temp_dir / "after.tmp"
    new_tmp.write_text(f"tmp={CANARY_EMAIL}", encoding="utf-8")
    os.utime(new_tmp, (1_700_000_600.0, 1_700_000_600.0))

    for var, val in (
        ("APPDATA", str(appdata)),
        ("LOCALAPPDATA", str(localappdata)),
        ("USERPROFILE", str(userprofile)),
        ("PROGRAMDATA", str(programdata)),
        ("TEMP", str(temp_dir)),
        ("TMP", str(temp_dir)),
    ):
        monkeypatch.setenv(var, val)

    fake_reg = FakeRegistryBackend(
        values={r"Software\AegisTargetWin": [("LastPassword", CANARY_PWD, REG_SZ)]}
    )
    plan = LaunchPlan(
        "portable",
        tmp_path / "src",
        "AegisTargetWin.exe",
        portable_copy / "AegisTargetWin.exe",
        None,
        "AegisTargetWin",
        None,
    )
    driver = WindowsDriver(
        RunConfig(),
        FakeClock(),
        run_dir,
        allow_unisolated=True,
        launch_plan=plan,
        registry_backend=fake_reg,
        wall=lambda: 1_700_000_500.0,
    )
    assert Capability.APP_STORAGE_READ in driver.capabilities()

    scan = driver.scan_storage((CANARY_PWD, CANARY_EMAIL))
    assert scan.supported is True
    assert scan.error is None
    assert scan.files_scanned == 3  # login_draft.json + portable_note.txt + after.tmp; old TEMP atlandı
    hit_keys = {(h.store, h.path, h.location, h.value) for h in scan.hits}
    assert ("files", r"%APPDATA%\AegisTargetWin\login_draft.json", "", CANARY_PWD) in hit_keys
    assert ("files", r"%TEMP%\after.tmp", "", CANARY_EMAIL) in hit_keys
    assert ("registry", r"HKCU\Software\AegisTargetWin", "LastPassword", CANARY_PWD) in hit_keys
    assert any(
        h.store == "files" and h.path.endswith("portable_note.txt") and h.value == CANARY_EMAIL
        for h in scan.hits
    )
    assert not any(h.path.endswith("AegisTargetWin.dll") for h in scan.hits)

    # Plan yoksa veya arka uç beklenmeyen hata verirse istisna fırlatmaz, error döner.
    no_plan_driver = WindowsDriver(RunConfig(), FakeClock(), run_dir, allow_unisolated=True)
    err_scan = no_plan_driver.scan_storage((CANARY_PWD,))
    assert err_scan.supported is True
    assert err_scan.error is not None

    class _BrokenRegistry:
        def enum_subkeys(self, path: str) -> Sequence[str]:
            del path
            raise RuntimeError("beklenmeyen hata")

        def enum_values(self, path: str) -> Sequence[tuple[str, Any, int]]:
            del path
            raise RuntimeError("beklenmeyen hata")

    broken_driver = WindowsDriver(
        RunConfig(),
        FakeClock(),
        run_dir,
        allow_unisolated=True,
        launch_plan=plan,
        registry_backend=_BrokenRegistry(),
        wall=lambda: 1_700_000_500.0,
    )
    broken_scan = broken_driver.scan_storage((CANARY_PWD,))
    assert broken_scan.supported is True
    assert broken_scan.error is not None
    assert "RuntimeError" in broken_scan.error


def test_shorten_path_and_expand_registry_keys_edge_cases() -> None:
    env = {
        "USERPROFILE": r"C:\Users\demo",
        "APPDATA": r"C:\Users\demo\AppData\Roaming",
        "LOCALAPPDATA": r"C:\Users\demo\AppData\Local",
        "TEMP": r"C:\Users\demo\AppData\Local\Temp",
    }
    assert shorten_path(r"C:\Users\demo\AppData\Roaming\App\a.json", env) == r"%APPDATA%\App\a.json"
    assert shorten_path(r"C:\Users\demo\AppData\Local\Temp\x.tmp", env) == r"%TEMP%\x.tmp"
    assert (
        shorten_path(r"C:\Users\demo\AppData\LocalLow\App\b.dat", env)
        == r"%USERPROFILE%\AppData\LocalLow\App\b.dat"
    )
    assert expand_registry_keys(
        [r"Software\{app}", r"HKCU\Software\{app}", r"HKEY_CURRENT_USER\Software\{app}\Sub"],
        "AegisTargetWin",
    ) == [r"Software\AegisTargetWin", r"Software\AegisTargetWin\Sub"]
