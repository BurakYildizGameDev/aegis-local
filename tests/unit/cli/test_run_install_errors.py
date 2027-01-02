"""`aegis run` seçenek, eksik dosya, bozuk APK, kurulum reddi ve bölünmüş APK hata yolları."""

from __future__ import annotations

import shlex
import struct
import zipfile
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.commands import run as run_cmd
from aegis.core.errors import ConfigError, ExitCode, InstallFailed
from aegis.core.models import DeviceInfo, Platform, PreflightReport
from aegis.drivers.android import install as install_module
from aegis.drivers.android.adb import AdbClient, CompletedCommand
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import ApkMeta, install, read_apk_meta, select_splits

runner = CliRunner()

_SAMPLE_META = ApkMeta(
    package="com.example.demo",
    version_name="1.0",
    version_code="10",
    min_sdk=26,
    target_sdk=34,
    abis=("x86_64",),
    debuggable=True,
    launcher="com.example.demo.MainActivity",
    activities=("com.example.demo.MainActivity",),
)

_DEVICE_X86_64 = DeviceInfo(
    platform=Platform.ANDROID,
    device_id="emulator-5554",
    os_version="14",
    api_level=34,
    abi="x86_64",
    screen_width=1080,
    screen_height=2400,
    is_emulator=True,
)


def _done(stdout: str = "", rc: int = 0, stderr: str = "") -> CompletedCommand:
    return CompletedCommand(("adb",), rc, stdout, stderr, 0.0)


class _FakeAdb(AdbClient):
    """Gerçek adb süreci açmadan kurulum ve cihaz sorgularını karşılayan sahte istemci."""

    def __init__(
        self,
        serial: str | None = "emulator-5554",
        *,
        device_abi: str = "x86_64",
        device_api: int = 34,
        installed_version: str | None = None,
    ) -> None:
        super().__init__(Path("adb"), serial)
        self.device_abi = device_abi
        self.device_api = device_api
        self.installed_version = installed_version
        self.calls: list[tuple[str, ...]] = []
        self.responses: dict[str, list[CompletedCommand]] = {}

    def for_serial(self, serial: str) -> _FakeAdb:
        self.serial = serial
        return self

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        self.calls.append(args)
        if args and (queued := self.responses.get(args[0])):
            return queued.pop(0)
        if args and args[0] == "shell":
            return self._handle_shell(shlex.split(args[1]))
        return _done()

    def _handle_shell(self, argv: list[str]) -> CompletedCommand:
        if argv == ["getprop"]:
            return _done(
                f"[ro.build.version.sdk]: [{self.device_api}]\n"
                "[ro.build.version.release]: [14]\n"
                f"[ro.product.cpu.abi]: [{self.device_abi}]\n"
                "[ro.product.model]: [FakeEmulator]\n"
                "[ro.kernel.qemu]: [1]\n"
            )
        if argv == ["wm", "size"]:
            return _done("Physical size: 1080x2400\n")
        if argv == ["wm", "density"]:
            return _done("Physical density: 420\n")
        if argv[:1] == ["date"]:
            return _done("1700000000000000000\n")
        if argv[:2] == ["pm", "path"]:
            if self.installed_version is None:
                return _done("", rc=1)
            return _done(f"package:/data/app/{argv[2]}/base.apk\n")
        if argv[:2] == ["dumpsys", "package"]:
            if self.installed_version is None:
                return _done("")
            return _done(f"  versionCode={self.installed_version} minSdk=26 targetSdk=34\n")
        return _done()


def _make_zip_apk(path: Path, members: dict[str, bytes] | None = None) -> Path:
    files = {"AndroidManifest.xml": b"\x03\x00"} if members is None else members
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return path


def _write_fake_model(path: Path) -> Path:
    path.write_text(
        "app_id: com.example.fake\n"
        "start: home\n"
        "screens:\n"
        "  home:\n"
        "    elements:\n"
        '      - {id: ok, type: button, text: "Tamam"}\n',
        encoding="utf-8",
    )
    return path


def _wire_android_cli(monkeypatch: pytest.MonkeyPatch, adb: _FakeAdb, meta: ApkMeta = _SAMPLE_META) -> None:
    monkeypatch.setattr(run_cmd, "read_apk_meta", lambda _path: meta)
    monkeypatch.setattr(run_cmd, "_android_device", lambda _cfg, _run_dir: (adb, None))
    monkeypatch.setattr(AndroidDriver, "preflight", lambda _self: PreflightReport(checks=()))


# ------------------------------------------------ geçersiz seçenek birleşimleri
@pytest.mark.parametrize(("platform_name", "artifact_name"), [("android", "app.apk"), ("ios", "Demo.app")])
def test_app_id_rejected_on_android_and_ios(tmp_path: Path, platform_name: str, artifact_name: str) -> None:
    """`--app-id` seçeneği Android ve iOS platformlarında yapılandırma hatasıyla reddedilir."""
    out_dir = tmp_path / "reports"
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            platform_name,
            "--artifact",
            str(tmp_path / artifact_name),
            "--app-id",
            "com.example.app",
            "--out",
            str(out_dir),
        ],
    )
    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "--app-id" in result.output
    assert "windows" in result.output.lower()
    assert not out_dir.exists()


@pytest.mark.parametrize(
    ("platform_name", "flag"),
    [
        ("fake", "--allow-install"),
        ("android", "--allow-install"),
        ("ios", "--allow-install"),
        ("ios", "--allow-unisolated"),
        ("ios", "--allow-clear-data"),
    ],
)
def test_windows_safety_flags_rejected_on_other_platforms(
    tmp_path: Path, platform_name: str, flag: str
) -> None:
    """Windows izin bayrakları diğer platformlarla birlikte verilince çıkış kodu 3 döner."""
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            platform_name,
            "--artifact",
            str(tmp_path / "hedef"),
            flag,
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "windows" in result.output.lower()


def test_driver_endpoint_rejected_on_ios(tmp_path: Path) -> None:
    """`--driver-endpoint` seçeneği iOS platformunda desteklenmediği için reddedilir."""
    token = tmp_path / "token.txt"
    token.write_text("gizli", encoding="utf-8")
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "ios",
            "--artifact",
            str(tmp_path / "Demo.app"),
            "--driver-endpoint",
            "127.0.0.1:9999",
            "--token-file",
            str(token),
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "--driver-endpoint" in result.output
    assert "ios" in result.output.lower()


@pytest.mark.parametrize("platform_name", ["fake", "ios"])
@pytest.mark.parametrize("proxy_mode", ["proxy", "chaos", "offline_mock"])
def test_proxy_options_rejected_on_unsupported_platforms(
    tmp_path: Path, platform_name: str, proxy_mode: str
) -> None:
    """Ağ yakalama ve kaos seçenekleri fake ve iOS platformlarında reddedilir."""
    args = [
        "run",
        "--platform",
        platform_name,
        "--artifact",
        str(tmp_path / "hedef"),
        "--out",
        str(tmp_path / "reports"),
    ]
    if proxy_mode == "proxy":
        args.append("--enable-proxy")
    elif proxy_mode == "chaos":
        args.append("--enable-proxy-chaos")
    else:
        flows = tmp_path / "flows.mitm"
        flows.write_bytes(b"5:dummy")
        args += ["--offline-mock", str(flows)]
    result = runner.invoke(app, args)
    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "android" in result.output.lower()
    assert "windows" in result.output.lower()


def test_windows_proxy_and_shortcut_rejected_with_driver_endpoint(tmp_path: Path) -> None:
    """Windows uzak ajanda ağ yakalama ve `.lnk` kısayolu yapılandırma hatasıyla reddedilir."""
    exe = tmp_path / "demo.exe"
    exe.write_bytes(b"MZ")
    proxy_res = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "windows",
            "--artifact",
            str(exe),
            "--enable-proxy",
            "--driver-endpoint",
            "127.0.0.1:9999",
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert proxy_res.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "uzak ajan" in proxy_res.output.lower()

    shortcut = tmp_path / "demo.lnk"
    shortcut.write_bytes(b"L\x00\x00\x00")
    lnk_res = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "windows",
            "--artifact",
            str(shortcut),
            "--driver-endpoint",
            "127.0.0.1:9999",
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert lnk_res.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "kısayol" in lnk_res.output.lower()


@pytest.mark.parametrize("endpoint", ["localhost", "127.0.0.1:abc", ":8080"])
def test_driver_endpoint_requires_token_and_host_port_format(tmp_path: Path, endpoint: str) -> None:
    """Uzak ajan bağlantısı token dosyası olmadan ve bozuk `host:port` biçimiyle reddedilir."""
    model = _write_fake_model(tmp_path / "model.yaml")
    no_token = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(model),
            "--driver-endpoint",
            "127.0.0.1:9999",
            "--out",
            str(tmp_path / "reports_notok"),
        ],
    )
    assert no_token.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "--token-file" in no_token.output

    token = tmp_path / "agent.tok"
    token.write_text("tok123", encoding="utf-8")
    bad_ep = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(model),
            "--driver-endpoint",
            endpoint,
            "--token-file",
            str(token),
            "--out",
            str(tmp_path / "reports_badep"),
        ],
    )
    assert bad_ep.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "host:port" in bad_ep.output


def test_invalid_format_and_mode_options(tmp_path: Path) -> None:
    """Bilinmeyen rapor biçimi ve bilinmeyen koşu modu geçerli seçenekleri bildirerek reddedilir."""
    model = _write_fake_model(tmp_path / "model.yaml")
    bad_fmt = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(model),
            "--format",
            "xml",
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert bad_fmt.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "xml" in bad_fmt.output
    assert "json" in bad_fmt.output

    bad_mode = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(model),
            "--mode",
            "turbo",
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert bad_mode.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "turbo" in bad_mode.output
    assert "quick" in bad_mode.output


@pytest.mark.parametrize(("flag", "value"), [("--device", "emulator-5554"), ("--avd", "aegis34")])
def test_android_device_flags_rejected_on_non_android(tmp_path: Path, flag: str, value: str) -> None:
    """Android'e özgü `--device` ve `--avd` bayrakları fake platformda reddedilmelidir."""
    model = _write_fake_model(tmp_path / "model.yaml")
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(model),
            flag,
            value,
            "--duration",
            "1",
            "--fail-on",
            "none",
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert flag in result.output or "android" in result.output.lower()


# ------------------------------------------------ eksik dosya
@pytest.mark.parametrize(
    ("platform_name", "missing_name"),
    [
        ("android", "yok.apk"),
        ("fake", "yok.yaml"),
        ("ios", "Yok.app"),
        ("windows", "yok.exe"),
    ],
)
def test_missing_artifact_exits_config_error_without_creating_run_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform_name: str, missing_name: str
) -> None:
    """Olmayan hedef dosya tüm platformlarda çıkış kodu 3 verir ve koşu klasörü oluşturmaz."""

    def unexpected_device(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Eksik dosyada cihaza erişilmemeli")

    monkeypatch.setattr(run_cmd, "_android_device", unexpected_device)
    out_dir = tmp_path / "reports"
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            platform_name,
            "--artifact",
            str(tmp_path / missing_name),
            "--out",
            str(out_dir),
        ],
    )
    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "hata:" in result.output
    assert not out_dir.exists()


@pytest.mark.parametrize("option_kind", ["config", "suppressions", "token"])
def test_missing_auxiliary_files_exit_config_error(tmp_path: Path, option_kind: str) -> None:
    """Eksik `--config`, `--suppressions` ve `--token-file` dosyaları açık hatayla reddedilir."""
    model = _write_fake_model(tmp_path / "model.yaml")
    args = [
        "run",
        "--platform",
        "fake",
        "--artifact",
        str(model),
        "--out",
        str(tmp_path / "reports"),
    ]
    if option_kind == "config":
        args += ["--config", str(tmp_path / "yok_config.yaml")]
    elif option_kind == "suppressions":
        args += ["--suppressions", str(tmp_path / "yok_suppressions.yaml")]
    else:
        args += ["--driver-endpoint", "127.0.0.1:9999", "--token-file", str(tmp_path / "yok.tok")]
    result = runner.invoke(app, args)
    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "hata:" in result.output


# ------------------------------------------------ bozuk APK
@pytest.mark.parametrize(
    ("case", "expected_fragment"),
    [
        ("plain_text", "ZIP/APK"),
        ("no_manifest", "AndroidManifest.xml"),
        ("empty_dir", ".apk yok"),
        ("broken_apks", "paket açılamadı"),
        ("empty_apks", "kurulabilir APK yok"),
    ],
)
def test_corrupt_apk_rejected_by_cli_before_device_access(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, case: str, expected_fragment: str
) -> None:
    """Bozuk APK, manifestsiz ZIP, boş klasör ve bozuk `.apks` cihaza gitmeden reddedilir."""

    def unexpected_device(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Bozuk APK için cihaz seçimine geçilmemeli")

    monkeypatch.setattr(run_cmd, "_android_device", unexpected_device)
    if case == "plain_text":
        artifact = tmp_path / "bozuk.apk"
        artifact.write_text("gercek apk degil", encoding="utf-8")
    elif case == "no_manifest":
        artifact = _make_zip_apk(tmp_path / "manifestsiz.apk", {"classes.dex": b"dex"})
    elif case == "empty_dir":
        artifact = tmp_path / "bos_klasor"
        artifact.mkdir()
    elif case == "broken_apks":
        artifact = tmp_path / "bozuk.apks"
        artifact.write_bytes(b"bozuk-arsiv")
    else:
        artifact = _make_zip_apk(tmp_path / "bos.apks", {"toc.pb": b"", "notlar.txt": b"x"})
    out_dir = tmp_path / "reports"
    result = runner.invoke(
        app,
        ["run", "--platform", "android", "--artifact", str(artifact), "--out", str(out_dir)],
    )
    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert expected_fragment in result.output
    assert not out_dir.exists()


def test_apk_with_corrupt_manifest_rejected_by_cli(tmp_path: Path) -> None:
    """Geçerli ZIP olup bozuk `AndroidManifest.xml` taşıyan APK CLI'da çıkış kodu 3 ile reddedilir."""
    pytest.importorskip("androguard")
    artifact = _make_zip_apk(tmp_path / "bozuk_manifest.apk", {"AndroidManifest.xml": b"bozuk-axml"})
    out_dir = tmp_path / "reports"
    result = runner.invoke(
        app,
        ["run", "--platform", "android", "--artifact", str(artifact), "--out", str(out_dir)],
    )
    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "hata:" in result.output
    assert not out_dir.exists()


def test_corrupt_zip_central_directory_reports_config_error(tmp_path: Path) -> None:
    """EOCD imzalı ama bozuk merkez dizinli APK yakalanmamış istisna yerine çıkış 3 vermelidir."""
    eocd = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 1, 1, 46, 0, 0)
    broken = tmp_path / "bozuk_eocd.apk"
    broken.write_bytes(b"X" * 46 + eocd)
    assert zipfile.is_zipfile(broken)
    result = runner.invoke(
        app,
        ["run", "--platform", "android", "--artifact", str(broken), "--out", str(tmp_path / "reports")],
    )
    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "hata:" in result.output


# ------------------------------------------------ kurulum reddi (INSTALL_FAILED_*)
@pytest.mark.parametrize(
    ("stdout", "stderr", "rc", "expected_code"),
    [
        (
            "Performing Streamed Install\n"
            "adb: failed to install app.apk: Failure [INSTALL_FAILED_OLDER_SDK: Requires newer sdk]",
            "",
            1,
            "INSTALL_FAILED_OLDER_SDK",
        ),
        (
            "Performing Streamed Install\n",
            "adb: failed to install app.apk: Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]\n",
            1,
            "INSTALL_FAILED_INSUFFICIENT_STORAGE",
        ),
        (
            "adb: failed to install app.apk: Failure [INSTALL_PARSE_FAILED_NO_CERTIFICATES]\n",
            "",
            1,
            "INSTALL_PARSE_FAILED_NO_CERTIFICATES",
        ),
        (
            "Failure [INSTALL_FAILED_INVALID_APK: Package couldn't be installed]\n",
            "",
            0,
            "INSTALL_FAILED_INVALID_APK",
        ),
        (
            "Failure [INSTALL_FAILED_USER_RESTRICTED: Install canceled by user]\n",
            "",
            0,
            "INSTALL_FAILED_USER_RESTRICTED",
        ),
    ],
)
def test_install_reports_failure_code_across_rejection_reasons(
    stdout: str, stderr: str, rc: int, expected_code: str
) -> None:
    """`adb install` rc=0 dönse ya da stderr'e yazsa bile `INSTALL_FAILED_*` nedeni kullanıcıya iletilir."""
    adb = _FakeAdb()
    adb.responses["install"] = [_done(stdout, rc=rc, stderr=stderr)]
    with pytest.raises(InstallFailed) as exc_info:
        install(adb, [Path("app.apk")])
    assert exc_info.value.code == expected_code
    assert expected_code in str(exc_info.value)


def test_install_rejects_rc0_without_success_or_with_mixed_failure() -> None:
    """`Success` içermeyen veya hem `Success` hem `INSTALL_FAILED_*` içeren rc=0 çıktı reddedilir."""
    adb = _FakeAdb()
    adb.responses["install"] = [_done("Performing Streamed Install\n", rc=0)]
    with pytest.raises(InstallFailed) as silent_exc:
        install(adb, [Path("app.apk")])
    assert silent_exc.value.code is None

    adb.responses["install"] = [_done("Success\nFailure [INSTALL_FAILED_ABORTED]\n", rc=0)]
    with pytest.raises(InstallFailed) as mixed_exc:
        install(adb, [Path("app.apk")])
    assert mixed_exc.value.code == "INSTALL_FAILED_ABORTED"
    assert "INSTALL_FAILED_ABORTED" in str(mixed_exc.value)


def test_install_combines_test_only_downgrade_and_incompatible_recovery() -> None:
    """TEST_ONLY, DOWNGRADE ve izinli UPDATE_INCOMPATIBLE toparlanır; tekrar eden hata durur."""
    adb = _FakeAdb()
    adb.responses["install"] = [
        _done("Failure [INSTALL_FAILED_TEST_ONLY]\n", rc=1),
        _done("Failure [INSTALL_FAILED_VERSION_DOWNGRADE]\n", rc=1),
        _done("Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE]\n", rc=1),
        _done("Success\n", rc=0),
    ]
    adb.responses["uninstall"] = [_done("Success\n", rc=0)]
    flags = install(adb, [Path("app.apk")], package="com.example.demo", allow_uninstall_existing=True)
    assert flags == ["-t", "-d"]
    assert ("uninstall", "com.example.demo") in adb.calls

    adb_repeat = _FakeAdb()
    adb_repeat.responses["install"] = [
        _done("Failure [INSTALL_FAILED_VERSION_DOWNGRADE]\n", rc=1),
        _done("Failure [INSTALL_FAILED_VERSION_DOWNGRADE]\n", rc=1),
    ]
    with pytest.raises(InstallFailed) as exc_info:
        install(adb_repeat, [Path("app.apk")])
    assert exc_info.value.code == "INSTALL_FAILED_VERSION_DOWNGRADE"
    assert "INSTALL_FAILED_VERSION_DOWNGRADE" in str(exc_info.value)


@pytest.mark.parametrize(
    ("adb_output", "expected_fragments"),
    [
        (
            "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]\n",
            ("farklı imzayla kurulu", "allow_uninstall_existing"),
        ),
        (
            "Failure [INSTALL_FAILED_OLDER_SDK: Requires newer sdk]\n",
            ("INSTALL_FAILED_OLDER_SDK",),
        ),
        (
            "Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]\n",
            ("INSTALL_FAILED_INSUFFICIENT_STORAGE",),
        ),
    ],
)
def test_cli_run_surfaces_install_rejection_reasons_to_user(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    adb_output: str,
    expected_fragments: tuple[str, ...],
) -> None:
    """`aegis run` sırasında kurulum reddedilince çıkış kodu 2 döner ve neden kullanıcıya yazılır."""
    apk = _make_zip_apk(tmp_path / "app.apk")
    adb = _FakeAdb()
    adb.responses["install"] = [_done(adb_output, rc=1)]
    _wire_android_cli(monkeypatch, adb)
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "android",
            "--artifact",
            str(apk),
            "--no-static",
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert result.exit_code == int(ExitCode.TOOL_ERROR)
    for fragment in expected_fragments:
        assert fragment in result.output


def test_cli_run_fails_clearly_when_installed_package_cannot_be_verified(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`adb install` başarılı görünse de paket doğrulanamazsa CLI açık hatayla durur."""
    apk = _make_zip_apk(tmp_path / "app.apk")
    adb = _FakeAdb(installed_version=None)
    adb.responses["install"] = [_done("Success\n", rc=0)]
    _wire_android_cli(monkeypatch, adb)
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "android",
            "--artifact",
            str(apk),
            "--no-static",
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert result.exit_code == int(ExitCode.TOOL_ERROR)
    assert "doğrulanamadı" in result.output


def test_update_incompatible_after_failed_uninstall_reports_actual_cause() -> None:
    """Kaldırmaya izin verildiği hâlde kaldırma başarısızsa mesaj 'kaldırılmadı' dememelidir."""
    adb = _FakeAdb()
    incompatible = "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]\n"
    adb.responses["install"] = [_done(incompatible, rc=1), _done(incompatible, rc=1)]
    adb.responses["uninstall"] = [_done("Failure [DELETE_FAILED_INTERNAL_ERROR]\n", rc=1)]
    with pytest.raises(InstallFailed) as exc_info:
        install(adb, [Path("app.apk")], package="com.example.demo", allow_uninstall_existing=True)
    assert exc_info.value.code == "INSTALL_FAILED_UPDATE_INCOMPATIBLE"
    assert "kaldırılamadı" in str(exc_info.value)
    assert "kaldırılmadı" not in str(exc_info.value)
    assert "allow_uninstall_existing: true" not in str(exc_info.value)
    install_calls = [call for call in adb.calls if call and call[0] == "install"]
    assert len(install_calls) == 1


def test_update_incompatible_persisting_after_uninstall_reports_profile_hint() -> None:
    """Kaldırma başarılı olup ikinci kurulum yine imza uyumsuzluğu verirse profil ipucu verilir."""
    adb = _FakeAdb()
    incompatible = "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]\n"
    adb.responses["install"] = [_done(incompatible, rc=1), _done(incompatible, rc=1)]
    adb.responses["uninstall"] = [_done("Success\n", rc=0)]
    with pytest.raises(InstallFailed) as exc_info:
        install(adb, [Path("app.apk")], package="com.example.demo", allow_uninstall_existing=True)
    message = str(exc_info.value)
    assert exc_info.value.code == "INSTALL_FAILED_UPDATE_INCOMPATIBLE"
    assert "kaldırıldı" in message
    assert "profil" in message
    assert "allow_uninstall_existing" not in message
    uninstall_calls = [call for call in adb.calls if call and call[0] == "uninstall"]
    assert uninstall_calls == [("uninstall", "com.example.demo")]


# ------------------------------------------------ bölünmüş APK
def test_split_apk_install_multiple_retries_and_reports_rejection() -> None:
    """Bölünmüş APK kurulumu `-t` ile yeniden denerken tüm parçaları korur ve reddi açıkça bildirir."""
    splits = [Path("base.apk"), Path("split_config.x86_64.apk"), Path("split_config.tr.apk")]
    adb = _FakeAdb()
    adb.responses["install-multiple"] = [
        _done("Failure [INSTALL_FAILED_TEST_ONLY]\n", rc=1),
        _done("Success\n", rc=0),
    ]
    flags = install(adb, splits)
    assert flags == ["-t"]
    assert adb.calls[-1] == (
        "install-multiple",
        "-r",
        "-g",
        "-t",
        "base.apk",
        "split_config.x86_64.apk",
        "split_config.tr.apk",
    )

    adb_reject = _FakeAdb()
    adb_reject.responses["install-multiple"] = [_done("Failure [INSTALL_FAILED_NO_MATCHING_ABIS]\n", rc=1)]
    with pytest.raises(InstallFailed) as exc_info:
        install(adb_reject, splits)
    assert exc_info.value.code == "INSTALL_FAILED_NO_MATCHING_ABIS"
    assert "INSTALL_FAILED_NO_MATCHING_ABIS" in str(exc_info.value)


def test_select_splits_skips_too_new_feature_and_handles_unknown_api_and_abi(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cihaz API'sinden yeni özellik parçası atlanır; bilinmeyen API/ABI'de güvenli seçim yapılır."""
    parts = {
        "base-21.apk": ("", 21),
        "base-30.apk": ("", 30),
        "feature-ok.apk": ("harita", 26),
        "feature-new.apk": ("yeni_ozellik", 35),
        "abi-arm64.apk": ("config.arm64_v8a", 21),
        "abi-armv7.apk": ("config.armeabi_v7a", 21),
        "abi-arm.apk": ("config.armeabi", 21),
    }
    monkeypatch.setattr(
        install_module,
        "_read_split",
        lambda path: install_module._Split(path, parts[path.name][0], parts[path.name][1]),
    )
    apks = [Path(name) for name in parts]

    selected = [p.name for p in select_splits(apks, _DEVICE_X86_64)]
    assert "feature-ok.apk" in selected
    assert "feature-new.apk" not in selected

    armv7_device = _DEVICE_X86_64.model_copy(update={"abi": "armeabi-v7a", "api_level": None})
    armv7_names = [p.name for p in select_splits(apks, armv7_device)]
    assert armv7_names[0] == "base-21.apk"
    assert "abi-armv7.apk" in armv7_names
    assert "abi-arm.apk" not in armv7_names
    assert "abi-arm64.apk" not in armv7_names

    unknown_abi = _DEVICE_X86_64.model_copy(update={"abi": ""})
    unknown_names = [p.name for p in select_splits(apks, unknown_abi)]
    assert "abi-arm64.apk" in unknown_names
    assert "abi-armv7.apk" not in unknown_names


def test_read_apk_meta_rejects_corrupt_split_part_in_split_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Bölünmüş APK klasöründe bozuk bir parça varsa `read_apk_meta` yapılandırma hatası verir."""

    class _ValidBaseStub:
        def is_valid_APK(self) -> bool:
            return True

        def get_files(self) -> list[str]:
            return ["AndroidManifest.xml"]

    split_dir = tmp_path / "split_app"
    split_dir.mkdir()
    _make_zip_apk(split_dir / "base.apk")
    (split_dir / "split_config.x86_64.apk").write_bytes(b"bozuk-parca")
    monkeypatch.setattr(install_module, "_open_apk", lambda _path: _ValidBaseStub())
    with pytest.raises(ConfigError, match="APK okunamadı"):
        read_apk_meta(split_dir)


def test_cli_run_split_apk_selects_device_splits_and_surfaces_rejection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`aegis run` bölünmüş APK klasöründen cihaza uyan parçaları kurar ve kurulum reddini bildirir."""
    split_dir = tmp_path / "splits"
    split_dir.mkdir()
    for name in ("base.apk", "split_config.x86_64.apk", "split_config.arm64_v8a.apk", "split_config.tr.apk"):
        _make_zip_apk(split_dir / name)
    split_names = {
        "base.apk": "",
        "split_config.x86_64.apk": "config.x86_64",
        "split_config.arm64_v8a.apk": "config.arm64_v8a",
        "split_config.tr.apk": "config.tr",
    }
    monkeypatch.setattr(
        install_module,
        "_read_split",
        lambda path: install_module._Split(path, split_names[path.name], 26),
    )
    adb = _FakeAdb(device_abi="x86_64", device_api=34)
    adb.responses["install-multiple"] = [_done("Failure [INSTALL_FAILED_NO_MATCHING_ABIS]\n", rc=1)]
    _wire_android_cli(monkeypatch, adb)
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "android",
            "--artifact",
            str(split_dir),
            "--no-static",
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert result.exit_code == int(ExitCode.TOOL_ERROR)
    assert "INSTALL_FAILED_NO_MATCHING_ABIS" in result.output
    install_calls = [call for call in adb.calls if call and call[0] == "install-multiple"]
    assert len(install_calls) == 1
    installed_names = [Path(arg).name for arg in install_calls[0] if arg.endswith(".apk")]
    assert installed_names[0] == "base.apk"
    assert set(installed_names[1:]) == {"split_config.x86_64.apk", "split_config.tr.apk"}
