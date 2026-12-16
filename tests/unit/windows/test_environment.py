from __future__ import annotations

from collections.abc import Callable

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.drivers.windows.environment import detect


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
    from aegis.core.models import ContractModel

    class FakeEnvironment(ContractModel):
        build: int = 26200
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


@pytest.mark.parametrize(("spec", "warns"), [(None, True), (object(), False)])
def test_doctor_warns_when_comtypes_missing(
    spec: object | None, warns: bool, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from aegis.core.models import ContractModel

    class FakeEnvironment(ContractModel):
        build: int = 26200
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
