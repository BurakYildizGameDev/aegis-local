from __future__ import annotations

from collections.abc import Callable

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.drivers.windows.environment import WindowsEnvironment, detect, support_level, warnings


def make_registry(
    build: int, kind: str, edition: str, smart: int | None = None
) -> Callable[[str, str], object | None]:
    values: dict[tuple[str, str], object] = {
        (r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "CurrentBuildNumber"): str(build),
        (r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "ProductName"): "Windows 10 Enterprise",
        (r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "EditionID"): edition,
        (r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "InstallationType"): kind,
        (r"SYSTEM\CurrentControlSet\Services\vmms", "Start"): 3,
    }
    if smart is not None:
        values[(r"SYSTEM\CurrentControlSet\Control\CI\Policy", "VerifiedAndReputablePolicyState")] = smart
    return lambda path, name: values.get((path, name))


PROBES = {
    "is_admin": lambda: True,
    "session": lambda: "console",
    "dpi": lambda: 120,
    "native_arch": lambda: "x64",
    "sandbox_installed": lambda: False,
    "wsb_available": lambda: False,
}


@pytest.mark.parametrize(
    ("build", "kind", "edition", "env", "version", "arch"),
    [
        (20348, "Server", "ServerDatacenter", {}, "Windows Server 2022", "x64"),
        (26100, "Server", "ServerDatacenter", {}, "Windows Server 2025", "x64"),
        (
            26200,
            "Client",
            "Enterprise",
            {"PROCESSOR_ARCHITECTURE": "AMD64", "PROCESSOR_ARCHITEW6432": "ARM64"},
            "Windows 11",
            "arm64",
        ),
        (19045, "Client", "Professional", {"PROCESSOR_ARCHITECTURE": "AMD64"}, "Windows 10", "x64"),
    ],
)
def test_windows_versions_and_architecture(
    build: int, kind: str, edition: str, env: dict[str, str], version: str, arch: str
) -> None:
    info = detect(registry=make_registry(build, kind, edition), env=env, probes=PROBES)
    assert info.version_name == version
    assert info.arch == arch
    assert info.edition == edition


@pytest.mark.parametrize(("value", "expected"), [(0, "off"), (1, "on"), (2, "evaluation"), (None, "unknown")])
def test_smart_app_control(value: int | None, expected: str) -> None:
    info = detect(registry=make_registry(26200, "Client", "Enterprise", value), env={}, probes=PROBES)
    assert info.smart_app_control == expected


def test_non_windows_requires_injected_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aegis.drivers.windows.environment.IS_WINDOWS", False)
    with pytest.raises(RuntimeError, match="yalnızca Windows"):
        detect()


def test_doctor_shows_windows_environment(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:

    class FakeEnvironment(WindowsEnvironment):
        build: int = 26200
        edition: str = "Professional"
        version_name: str = "Windows 11"
        installation_type: str = "Client"
        arch: str = "arm64"
        is_admin: bool = True
        sandbox_installed: bool = True
        wsb_available: bool = True
        hyperv_installed: bool = False
        smart_app_control: str = "on"
        session: str = "rdp"
        dpi: int | None = 144

    monkeypatch.setattr("aegis.cli.commands.doctor.win32.IS_WINDOWS", True)
    monkeypatch.setattr("aegis.cli.commands.doctor.detect_windows_environment", lambda: FakeEnvironment())
    result = CliRunner().invoke(app, ["doctor", "--platform", "fake", "--reports", str(tmp_path)])
    assert result.exit_code == 0
    assert "Windows 11 (build 26200)" in result.output
    assert "Smart App Control: on" in result.output
    assert "destek: test edildi" in result.output
    assert "uyarı: Smart App Control açık" in result.output
    assert "uyarı: uzak masaüstü oturumu" in result.output


@pytest.mark.parametrize(("spec", "warns"), [(None, True), (object(), False)])
def test_doctor_warns_when_comtypes_missing(
    spec: object | None, warns: bool, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:

    class FakeEnvironment(WindowsEnvironment):
        build: int = 26200
        edition: str = "Professional"
        version_name: str = "Windows 11"
        installation_type: str = "Client"
        arch: str = "amd64"
        is_admin: bool = False
        sandbox_installed: bool = False
        wsb_available: bool = False
        hyperv_installed: bool = False
        smart_app_control: str = "off"
        session: str = "console"
        dpi: int | None = 96

    monkeypatch.setattr("aegis.cli.commands.doctor.win32.IS_WINDOWS", True)
    monkeypatch.setattr("aegis.cli.commands.doctor.detect_windows_environment", lambda: FakeEnvironment())
    monkeypatch.setattr("aegis.cli.commands.doctor.importlib.util.find_spec", lambda name: spec)
    result = CliRunner().invoke(app, ["doctor", "--platform", "fake", "--reports", str(tmp_path)])
    assert result.exit_code == 0
    assert ("uv sync --extra windows" in result.output) is warns


def test_environment_records_screen_locked_probe() -> None:
    locked = detect(
        registry=make_registry(26200, "Client", "Enterprise"),
        env={},
        probes={**PROBES, "screen_locked": lambda: True},
    )
    unlocked = detect(
        registry=make_registry(26200, "Client", "Enterprise"),
        env={},
        probes={**PROBES, "screen_locked": lambda: False},
    )
    unknown = detect(registry=make_registry(26200, "Client", "Enterprise"), env={}, probes=PROBES)
    assert locked.screen_locked is True
    assert unlocked.screen_locked is False
    assert unknown.screen_locked is None


@pytest.mark.parametrize(
    ("build", "kind", "edition", "level"),
    [
        (26300, "Client", "Professional", "test edildi"),
        (26200, "Client", "Enterprise", "test edildi"),
        (26100, "Client", "Professional", "en iyi çabayla"),
        (28000, "Client", "Core", "en iyi çabayla"),
        (22631, "Client", "Core", "desteklenmiyor"),
        (19045, "Client", "Core", "en iyi çabayla"),
        (19044, "Client", "EnterpriseS", "en iyi çabayla"),
        (19044, "Client", "Professional", "desteklenmiyor"),
        (26100, "Server", "ServerDatacenter", "test edildi"),
        (20348, "Server", "ServerDatacenter", "test edildi"),
        (17763, "Server", "ServerDatacenter", "desteklenmiyor"),
    ],
)
def test_support_level_follows_the_roadmap_table(build: int, kind: str, edition: str, level: str) -> None:
    assert support_level(build, kind, edition) == level


def _detect(values: dict[str, object], **probes: object) -> WindowsEnvironment:
    base = make_registry(26200, "Client", "Enterprise")

    def read(path: str, name: str) -> object | None:
        return values[name] if name in values else base(path, name)

    extra = {name: (lambda value=value: value) for name, value in probes.items()}
    return detect(registry=read, env={}, probes={**PROBES, **extra})


def test_healthy_machine_has_no_warnings() -> None:
    assert warnings(_detect({}, session="console", screen_locked=False, pending_reboot=False)) == []


@pytest.mark.parametrize(
    ("values", "probes", "text"),
    [
        ({"SkuPolicyRequired": 1}, {}, "S modunda"),
        ({}, {"screen_locked": True}, "ekran kilitli"),
        ({}, {"session": "rdp"}, "uzak masaüstü"),
        ({}, {"pending_reboot": True}, "yeniden başlatma bekliyor"),
        ({"VerifiedAndReputablePolicyState": 1}, {"umci": True}, "Smart App Control açık"),
        ({"EnforcementMode": 1}, {}, "AppLocker politikası"),
        ({"VerifiedAndReputablePolicyState": 0}, {"umci": True}, "WDAC politikası"),
        ({"EnableControlledFolderAccess": 1}, {}, "denetimli klasör erişimi"),
    ],
)
def test_each_condition_gives_exactly_one_warning(
    values: dict[str, object], probes: dict[str, object], text: str
) -> None:
    found = warnings(_detect(values, **{"session": "console", **probes}))
    assert len(found) == 1
    assert text in found[0]


def test_audit_mode_is_not_reported() -> None:
    info = _detect({"EnforcementMode": 0, "EnableControlledFolderAccess": 2}, session="console")
    assert info.app_control == ()
    assert info.controlled_folder_access is False
