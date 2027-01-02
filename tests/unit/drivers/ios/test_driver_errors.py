"""iOS simülatör sürücüsünün hata yolları ve kurtarma davranışları (ADR 0052)."""

from __future__ import annotations

import base64
import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import AppNotRunning, ConfigError, DriverError, DriverTimeout, InstallFailed
from aegis.core.models import (
    Action,
    ActionType,
    Capability,
    DeviceEventType,
    Platform,
    ResetLevel,
    TargetSpec,
)
from aegis.drivers.ios import driver as module
from aegis.drivers.ios.driver import IosDriver
from aegis.drivers.ios.logs import LogLine, LogStream
from aegis.drivers.ios.simctl import Output, Simctl
from aegis.drivers.ios.wda import SPRINGBOARD, WdaClient, WdaError

from .test_ios_parts import RUNTIMES, SECRET, STDERR, make_app, node, report, screen

APP = "test.app"
WDA = "wda"
HOME = screen(
    node("TextField", (20, 100, 340, 40), rawIdentifier="not", placeholderValue="Not"),
    node("Button", (20, 200, 340, 30), rawIdentifier="kaydet", label="Kaydet"),
)


class FakeTime:
    """Sürücü modülünün duvar ve monoton saatini gerçek bekleme olmadan ilerletir."""

    def __init__(self) -> None:
        self._mono = 0.0
        self._wall = 0.0

    def monotonic(self) -> float:
        return self._mono

    def time(self) -> float:
        return self._wall

    def sleep(self, seconds: float) -> None:
        self._mono += seconds
        self._wall += seconds


class FakeLog(LogStream):
    """Alt süreç başlatmayan sahte günlük akışı."""

    def __init__(self, *_: str) -> None:
        self.lines: list[LogLine] = []
        self.running = False
        self.starts = 0
        self.stops = 0

    def start(self) -> None:
        self.running = True
        self.starts += 1

    @property
    def alive(self) -> bool:
        return self.running

    def drain(self) -> list[LogLine]:
        lines, self.lines = self.lines, []
        return lines

    def stop(self) -> None:
        self.running = False
        self.stops += 1


class ErrorPhone:
    """Hata enjekte edilebilen sahte simctl ve WebDriverAgent çifti."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.requests: list[tuple[str, Any]] = []
        self.pid = 100
        self.wda_pid = 500
        self.alive: set[int] = set()
        self.front = APP
        self.source: dict[str, Any] = HOME
        self.die_on_launch = False
        self.devices_payload: dict[str, Any] = {"devices": {}}
        self.runtimes_payload: dict[str, Any] = RUNTIMES
        self.data_dir_path: Path | None = None
        self.ps_output = "208208   0:02.57\n"
        self.session_seq = 0
        self.next_session: str | None = None
        self.simctl_rules: dict[str, Any] = {}
        self.wda_rules: dict[str, Any] = {}

    def run(self, argv: Sequence[str], timeout_s: float, env: Mapping[str, str] | None) -> Output:
        text = " ".join(argv).removeprefix("xcrun simctl ")
        self.calls.append(text)
        verb = argv[2] if len(argv) >= 3 and argv[0] == "xcrun" else argv[0]
        if verb in self.simctl_rules:
            outcome = self._consume(self.simctl_rules, verb, argv)
            if outcome is not None:
                return outcome
        if "list devices" in text:
            return Output(0, json.dumps(self.devices_payload))
        if "list runtimes" in text:
            return Output(0, json.dumps(self.runtimes_payload))
        if text.startswith("create "):
            return Output(0, "UDID-1\n")
        if text.startswith("launch "):
            bundle = argv[-1]
            if bundle == WDA:
                self.wda_pid += 1
                return Output(0, f"{bundle}: {self.wda_pid}\n")
            self.pid += 1
            self.alive = set() if self.die_on_launch else {self.pid}
            return Output(0, f"{bundle}: {self.pid}\n")
        if text.startswith("get_app_container "):
            return Output(0, f"{self.data_dir_path}\n" if self.data_dir_path is not None else "")
        if text.startswith("ps "):
            return Output(0, self.ps_output)
        return Output(0, "")

    def request(
        self, client: WdaClient, method: str, path: str, body: Any = None, timeout_s: float | None = None
    ) -> Any:
        prefix = f"/session/{client.session}" if client.session else ""
        short = path.removeprefix(prefix) if prefix and path.startswith(prefix) else path
        self.requests.append((short, body))
        if short in self.wda_rules:
            outcome = self._consume(self.wda_rules, short, (client, method, short, body))
            if outcome is not None:
                return outcome
        if method == "POST" and short == "/session":
            if self.next_session is not None:
                client.session = self.next_session
                self.next_session = None
            else:
                self.session_seq += 1
                client.session = f"S{self.session_seq}"
            return {"sessionId": client.session}
        if short == "/status":
            return {"ready": True}
        if short == "/wda/activeAppInfo":
            return {"bundleId": self.front, "pid": self.pid if self.front == APP else 1}
        if short.startswith("/source"):
            return self.source
        if short == "/screenshot":
            return base64.b64encode(b"\x89PNG").decode()
        return None

    @staticmethod
    def _consume(rules: dict[str, Any], key: str, arg: Any) -> Any:
        rule = rules[key]
        if isinstance(rule, list):
            if not rule:
                return None
            rule = rule.pop(0)
        if callable(rule):
            rule = rule(arg)
        if isinstance(rule, Exception):
            raise rule
        return rule


@pytest.fixture
def phone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ErrorPhone:
    """Sahte telefon, saat ve port yöneticisi; tüm geçici yollar tmp_path altındadır."""
    fake = ErrorPhone()
    fake_time = FakeTime()
    ports = iter(range(8100, 8200))
    monkeypatch.setattr(module, "time", fake_time)
    monkeypatch.setattr(module, "free_port", lambda: next(ports))
    monkeypatch.setattr(module, "OUTPUT_FALLBACK", tmp_path / "cikti-yedek")
    monkeypatch.setattr(
        WdaClient,
        "request",
        lambda self, m, p, body=None, timeout_s=None: fake.request(self, m, p, body, timeout_s),
    )
    return fake


@pytest.fixture
def build_driver(phone: ErrorPhone, tmp_path: Path) -> Callable[..., tuple[IosDriver, Path, Path]]:
    """İstenen iOS yapılandırmasıyla sahte sürücü, uygulama ve WDA klasörü üretir."""

    def _build(
        *,
        ios_cfg: dict[str, Any] | None = None,
        with_wda: bool = True,
        setup_now: bool = False,
        launch_now: bool = False,
    ) -> tuple[IosDriver, Path, Path]:
        wda_dir = tmp_path / "wda"
        wda_dir.mkdir(exist_ok=True)
        if with_wda and not (wda_dir / "WebDriverAgentRunner-Runner.app").exists():
            make_app(wda_dir / "WebDriverAgentRunner-Runner.app", CFBundleIdentifier=WDA)
        app_path = tmp_path / "Notlar.app"
        if not app_path.exists():
            make_app(app_path, CFBundleIdentifier=APP, CFBundleExecutable="Deney")
        run_root = tmp_path / "kosu"
        run_root.mkdir(exist_ok=True)
        reports_dir = tmp_path / "raporlar"
        reports_dir.mkdir(exist_ok=True)
        cfg_data: dict[str, Any] = {
            "wda_path": str(wda_dir),
            "wda_timeout_s": 2.0,
            "boot_timeout_s": 5.0,
            "crash_report_wait_s": 2.0,
            **(ios_cfg or {}),
        }
        config = RunConfig.model_validate({"platform": {"ios": cfg_data}})
        subject = IosDriver(
            config,
            FakeClock(),
            run_root,
            "K1",
            simctl=Simctl(phone.run),
            alive=lambda pid: pid in phone.alive,
            reports=reports_dir,
            log_factory=FakeLog,
        )
        if setup_now:
            subject.setup(TargetSpec(artifact_path=app_path, platform=Platform.IOS), None)
        if launch_now:
            subject.launch()
        return subject, app_path, wda_dir

    return _build


def _fake_log(driver: IosDriver) -> FakeLog:
    assert isinstance(driver._log, FakeLog)
    return driver._log


# ------------------------------------------------------------------ kurulum reddi
def test_setup_rejects_app_install_failure_and_teardown_cleans_simulator(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    tmp_path: Path,
) -> None:
    """Uygulama kurulumu reddedilince InstallFailed yükselir, teardown oluşturulan simülatörü siler."""
    driver, app_path, _ = build_driver()
    phone.simctl_rules["install"] = Output(1, "", "An application bundle was not found / incompatible arch")
    with pytest.raises(InstallFailed, match="incompatible arch"):
        driver.setup(TargetSpec(artifact_path=app_path, platform=Platform.IOS), None)
    assert driver._log is None
    assert not any(call.startswith("launch ") for call in phone.calls)
    record = tmp_path / "kosu" / module.SIMULATOR_RECORD
    assert record.exists()
    driver.teardown()
    assert "delete UDID-1" in phone.calls
    assert not record.exists()


def test_setup_rejects_wda_install_failure(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """WebDriverAgent kurulumu başarısızsa InstallFailed yükselir ve WDA başlatılmaz."""
    driver, app_path, _ = build_driver()
    phone.simctl_rules["install"] = [Output(0, ""), Output(1, "", "WDA imzası geçersiz")]
    with pytest.raises(InstallFailed, match="WDA imzası geçersiz"):
        driver.setup(TargetSpec(artifact_path=app_path, platform=Platform.IOS), None)
    assert not any(call.startswith("launch ") for call in phone.calls)
    assert driver._log is None
    driver.teardown()


def test_setup_fails_before_creating_simulator_when_wda_or_artifact_missing(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    tmp_path: Path,
) -> None:
    """WDA ya da geçerli .app yoksa simülatör oluşturulmadan kurulum reddedilir."""
    driver, app_path, _ = build_driver(with_wda=False)
    with pytest.raises(DriverError, match="WebDriverAgent bulunamadı"):
        driver.setup(TargetSpec(artifact_path=app_path, platform=Platform.IOS), None)
    assert phone.calls == []
    assert not (tmp_path / "kosu" / module.SIMULATOR_RECORD).exists()

    ipa = tmp_path / "uygulama.ipa"
    ipa.write_bytes(b"PK")
    driver_with_wda, _, _ = build_driver(with_wda=True)
    with pytest.raises(ConfigError, match="aegis static"):
        driver_with_wda.setup(TargetSpec(artifact_path=ipa, platform=Platform.IOS), None)
    assert phone.calls == []


def test_setup_records_notice_when_permission_grant_fails(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """İzin verme komutu başarısız olsa da kurulum sürer ve hata kısaltılarak bildirim olarak yazılır."""
    long_err = "X" * 350 + "SON_HATA"
    phone.simctl_rules["privacy"] = Output(1, "", long_err)
    driver, app_path, _ = build_driver()
    info = driver.setup(TargetSpec(artifact_path=app_path, platform=Platform.IOS), None)
    assert info.app_id == APP
    notices = driver.drain_notices()
    assert len(notices) == 1
    assert notices[0]["name"] == "permission_grant_failed"
    assert notices[0]["error"].endswith("SON_HATA")
    assert len(notices[0]["error"]) == 300
    driver.teardown()


def test_setup_times_out_when_wda_never_becomes_ready(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """WebDriverAgent süre sınırında hazır olmazsa setup DriverTimeout yükseltir."""
    phone.wda_rules["/status"] = DriverError("bağlantı reddedildi")
    driver, app_path, _ = build_driver()
    with pytest.raises(DriverTimeout, match="2 sn içinde açılmadı"):
        driver.setup(TargetSpec(artifact_path=app_path, platform=Platform.IOS), None)
    assert driver._log is None
    driver.teardown()


def test_setup_fails_when_wda_session_cannot_be_opened(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """WebDriverAgent boş oturum kimliği döndürürse setup DriverError yükseltir."""
    phone.next_session = ""
    driver, app_path, _ = build_driver()
    with pytest.raises(DriverError, match="oturumu açılamadı"):
        driver.setup(TargetSpec(artifact_path=app_path, platform=Platform.IOS), None)
    assert driver._log is None
    driver.teardown()


def test_methods_before_setup_raise_driver_error(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
) -> None:
    """setup() çağrılmadan sürücü yaşam döngüsü ve gözlem metotları kullanılamaz."""
    driver, _, _ = build_driver()
    for call in (
        driver.launch,
        driver.get_screen,
        driver.collect_telemetry,
        driver.foreground,
        lambda: driver.reset_app_state(ResetLevel.RESTART),
    ):
        with pytest.raises(DriverError, match=r"setup\(\)"):
            call()


# ------------------------------------------------------------------ açılmayan uygulama
def test_launch_failure_propagates_and_preserves_prior_crash(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Başlatma başarısızsa hata yükselir; önceki sürecin çökmesi kaybolmaz."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    driver._stream_path("err").write_text(STDERR, encoding="utf-8", newline="\n")
    phone.alive = set()

    phone.simctl_rules["launch"] = Output(1, "", "The request to open test.app failed")
    with pytest.raises(DriverError, match="failed"):
        driver.launch()
    assert not driver.collect_telemetry().process_alive
    events = driver.drain_events()
    assert [e.type for e in events] == [DeviceEventType.CRASH_MANAGED]

    phone.simctl_rules["launch"] = Output(0, "beklenmeyen çıktı\n")
    with pytest.raises(DriverError, match="süreç numarası okunamadı"):
        driver.launch()
    driver.teardown()


def test_launch_exits_early_when_app_dies_immediately_and_reports_swift_fatal(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    tmp_path: Path,
) -> None:
    """Açılır açılmaz ölen uygulamada 20 sn beklenmez; Swift fatalError özeti rapora yazılır."""
    driver, _, _ = build_driver(setup_now=True)
    phone.die_on_launch = True
    before = driver.now()
    driver.launch()
    assert driver.now() == before

    (tmp_path / "raporlar" / "swift.ips").write_text(
        "{}\n" + json.dumps(report(pid=phone.pid)), encoding="utf-8"
    )
    driver._stream_path("err").write_text(
        "Notlar/Giris.swift:12: Fatal error: Unexpectedly found nil while unwrapping an Optional value\n",
        encoding="utf-8",
    )
    events = driver.drain_events()
    assert len(events) == 1
    assert events[0].type is DeviceEventType.CRASH_NATIVE
    assert events[0].summary == "Unexpectedly found nil while unwrapping an Optional value"
    driver.teardown()


def test_launch_stops_waiting_after_timeout_when_app_never_reaches_foreground(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Süreç yaşayıp hiç öne gelmezse launch LAUNCH_WAIT_S sonunda döner ve arka planı bildirir."""
    driver, _, _ = build_driver(setup_now=True)
    phone.front = SPRINGBOARD
    before = driver.now()
    driver.launch()
    assert driver.now() - before >= module.LAUNCH_WAIT_S
    telemetry = driver.collect_telemetry()
    assert telemetry.process_alive is True
    assert telemetry.in_foreground is False
    driver.teardown()


def test_foreground_and_deep_link_errors_and_action_results(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Çalışmayan uygulama AppNotRunning verir; başarısız başlatma ve deep link ACTION_FAILED döner."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    phone.alive = set()
    with pytest.raises(AppNotRunning, match="çalışmıyor"):
        driver.foreground()

    phone.simctl_rules["openurl"] = Output(1, "", "Invalid URL scheme")
    with pytest.raises(DriverError, match="Invalid URL scheme"):
        driver.open_url("notlar://bozuk")

    bad_link = driver.perform(
        Action(action_id="A1", type=ActionType.OPEN_DEEP_LINK, payload="notlar://bozuk", origin="explorer")
    )
    assert bad_link.ok is False
    assert bad_link.error_code == "ACTION_FAILED"

    empty_link = driver.perform(
        Action(action_id="A2", type=ActionType.OPEN_DEEP_LINK, payload="", origin="explorer")
    )
    assert empty_link.ok is False
    assert empty_link.error_code == "ACTION_FAILED"

    phone.simctl_rules["launch"] = DriverTimeout("launch zaman aşımı")
    failed_launch = driver.perform(Action(action_id="A3", type=ActionType.LAUNCH, origin="recovery"))
    assert failed_launch.ok is False
    assert failed_launch.error_code == "ACTION_FAILED"
    assert failed_launch.error_detail is not None
    assert "DriverTimeout" in failed_launch.error_detail
    driver.teardown()


# ------------------------------------------------------------------ oturum kopması ve yeniden bağlanma
def test_session_drop_raises_immediately_and_reconnect_restores_observation(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Geçersiz oturum hatası bekletmeden yükselir; reconnect yeni port ve oturumla gözlemi geri getirir."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    old_port, old_session = driver.wda.port, driver.wda.session
    phone.wda_rules["/source?format=json"] = [WdaError("invalid session id", "Session does not exist")]

    before = driver.now()
    with pytest.raises(WdaError, match="invalid session id"):
        driver.get_screen()
    assert driver.now() == before

    assert driver.reconnect() is True
    assert driver.wda.port != old_port
    assert driver.wda.session != old_session
    assert driver.get_screen().is_target_app is True
    driver.teardown()


def test_wda_disconnect_propagates_and_does_not_write_partial_screenshot(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    tmp_path: Path,
) -> None:
    """WDA bağlantısı koparsa ekran okuması ve ekran görüntüsü hata verir, yarım dosya yazılmaz."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    phone.wda_rules["/wda/activeAppInfo"] = DriverTimeout("activeAppInfo zaman aşımı")
    with pytest.raises(DriverTimeout, match="activeAppInfo"):
        driver.get_screen()

    phone.wda_rules["/screenshot"] = DriverError("WebDriverAgent'a ulaşılamadı")
    shot = tmp_path / "goruntuler" / "ekran.png"
    with pytest.raises(DriverError, match="ulaşılamadı"):
        driver.capture_screenshot(shot)
    assert not shot.exists()
    driver.teardown()


def test_reconnect_returns_false_and_records_notice_on_wda_failure(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """WDA yeniden başlatılamazsa reconnect yükseltmez, False döner ve reconnect_failed bildirir."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    driver.drain_notices()

    phone.wda_rules["/status"] = DriverError("bağlantı yok")
    assert driver.reconnect() is False
    notices = driver.drain_notices()
    assert len(notices) == 1
    assert notices[0]["name"] == "reconnect_failed"
    assert "açılmadı" in notices[0]["error"]

    phone.wda_rules.pop("/status")
    phone.simctl_rules["launch"] = Output(149, "", "E" * 350)
    assert driver.reconnect() is False
    notices = driver.drain_notices()
    assert notices[0]["name"] == "reconnect_failed"
    assert len(notices[0]["error"]) <= 300
    driver.teardown()


def test_reconnect_returns_false_without_simulator_or_wda_bundle(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Simülatör yoksa, teardown sonrası ya da WDA paketi silinmişse reconnect False döner."""
    uninitialized, _, _ = build_driver()
    assert uninitialized.reconnect() is False
    assert phone.calls == []

    driver, _, wda_dir = build_driver(setup_now=True, launch_now=True)
    shutil.rmtree(wda_dir / "WebDriverAgentRunner-Runner.app")
    phone.calls.clear()
    assert driver.reconnect() is False
    assert phone.calls == []

    driver.teardown()
    assert driver.reconnect() is False


def test_dead_log_stream_is_restarted_on_drain_events(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
) -> None:
    """Kopan günlük akışı drain_events sırasında yeniden başlatılır ve teknik bildirim üretir."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    driver.drain_notices()
    stream = _fake_log(driver)
    stream.running = False
    stream.lines = [LogLine(0.0, 101, "agd", "yeniden geldi")]

    driver.drain_events()
    assert stream.alive is True
    assert stream.starts == 2
    assert any(n["name"] == "log_stream_restarted" for n in driver.drain_notices())
    assert [line.text for line in driver.drain_log_lines()] == ["agd(101): yeniden geldi"]
    driver.teardown()


def test_stale_is_not_running_on_dead_process_returns_empty_screen(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Ölmüş süreçte WDA 'is not running' demeyi sürdürürse süre sonunda boş ekran döner, çökmez."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    phone.alive = set()
    phone.wda_rules["/wda/activeAppInfo"] = {"bundleId": APP, "pid": None}
    phone.wda_rules["/source?format=json"] = WdaError(
        "stale element reference", f"Application {APP} is not running"
    )
    state = driver.get_screen()
    assert state.is_target_app is False
    assert state.tree_available is False
    assert state.foreground_app == ""
    driver.teardown()


# ------------------------------------------------------------------ kapanan simülatör
def test_simulator_boot_timeout_and_teardown_cleanup(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    tmp_path: Path,
) -> None:
    """Simülatör açılışta zaman aşımına uğrarsa kayıt kalır; teardown yarım simülatörü temizler."""
    phone.simctl_rules["bootstatus"] = DriverTimeout("simctl bootstatus: 5 sn içinde bitmedi")
    driver, app_path, _ = build_driver()
    with pytest.raises(DriverTimeout, match="bitmedi"):
        driver.setup(TargetSpec(artifact_path=app_path, platform=Platform.IOS), None)
    record = tmp_path / "kosu" / module.SIMULATOR_RECORD
    assert record.exists()
    driver.teardown()
    assert "delete UDID-1" in phone.calls
    assert not record.exists()


def test_simulator_create_failure_leaves_no_record_and_teardown_is_noop(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    tmp_path: Path,
) -> None:
    """Simülatör oluşturulamazsa kayıt dosyası yazılmaz ve teardown silme çağrısı yapmaz."""
    phone.simctl_rules["create"] = Output(1, "", "Invalid runtime")
    driver, app_path, _ = build_driver()
    with pytest.raises(DriverError, match="Invalid runtime"):
        driver.setup(TargetSpec(artifact_path=app_path, platform=Platform.IOS), None)
    assert not (tmp_path / "kosu" / module.SIMULATOR_RECORD).exists()
    phone.calls.clear()
    driver.teardown()
    assert phone.calls == []


def test_missing_configured_simulator_and_leftover_simulators_errors(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Seçili simülatör listede yoksa device_info hata verir; artık simülatörler ve bozuk JSON sınanır."""
    phone.devices_payload = {
        "devices": {
            "com.apple.CoreSimulator.SimRuntime.iOS-26-2": [
                {"udid": "U-KULLANICI", "name": "iPhone 17", "state": "Booted"},
                {"udid": "U-ARTIK", "name": "aegis-eski", "state": "Shutdown"},
            ]
        }
    }
    driver, _, _ = build_driver(ios_cfg={"simulator": "YOK-UDID"})
    with pytest.raises(DriverError, match="YOK-UDID"):
        driver.device_info()

    assert module.leftover_simulators(driver.simctl) == ["aegis-eski (U-ARTIK)"]

    phone.simctl_rules["list"] = Output(0, "{bozuk json")
    with pytest.raises(DriverError, match="okunamadı"):
        module.leftover_simulators(driver.simctl)


def test_simulator_shutdown_mid_run_reports_unknown_death_and_tolerates_sample_error(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simülatör ortada kapanınca ps/sample hataları yanlış ANR üretmez ve süreç ölümü bildirilir."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    driver.drain_notices()

    phone.simctl_rules["sample"] = DriverError("sample: simülatör kapandı")
    monkeypatch.setattr(module, "SLOW_TREE_S", 0.0)
    driver.get_screen()
    assert driver.drain_events() == []
    assert any(n["name"] == "slow_screen" and "sample:" in n["main_thread"] for n in driver.drain_notices())

    phone.ps_output = ""
    telemetry = driver.collect_telemetry()
    assert telemetry.process_alive is True
    assert telemetry.memory_kb is None
    assert telemetry.cpu_percent is None

    phone.alive = set()
    before = driver.now()
    events = driver.drain_events()
    assert driver.now() - before >= 2.0
    assert len(events) == 1
    assert events[0].type is DeviceEventType.PROCESS_DIED
    assert "neden bilinmiyor" in events[0].summary
    driver.teardown()


def test_teardown_clears_udid_when_chosen_simulator_uninstall_fails(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Kapanan seçili simülatörde uninstall hata verse de teardown sonrası sürücü ayrılmış olmalıdır."""
    driver, _, _ = build_driver(ios_cfg={"simulator": "BENIM"}, setup_now=True)
    phone.simctl_rules["uninstall"] = Output(149, "", "Unable to lookup in current state: Shutdown")
    with pytest.raises(DriverError, match="Shutdown"):
        driver.teardown()
    phone.calls.clear()
    assert driver.reconnect() is False
    assert phone.calls == []


def test_preflight_blocks_on_macos_when_xcrun_runtime_or_wda_missing(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """macOS ön denetimi xcrun, iOS çalışma zamanı ya da WDA eksikse engelleyici bildirmelidir."""
    monkeypatch.setattr(module, "is_macos", lambda: True)
    driver, _, wda_dir = build_driver()

    monkeypatch.setattr(shutil, "which", lambda _: None)
    report_no_xcrun = driver.preflight()
    assert report_no_xcrun.blocked is True
    assert any(c.name == "simulator" and not c.ok and "xcrun" in c.detail for c in report_no_xcrun.checks)

    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/xcrun")
    phone.runtimes_payload = {"runtimes": []}
    report_no_runtime = driver.preflight()
    assert report_no_runtime.blocked is True
    assert any(c.name == "simulator" and not c.ok for c in report_no_runtime.checks)

    phone.runtimes_payload = RUNTIMES
    no_wda_driver, _, _ = build_driver(ios_cfg={"wda_path": str(tmp_path / "yok-wda")})
    report_no_wda = no_wda_driver.preflight()
    assert report_no_wda.blocked is True
    assert any(
        c.name == "webdriveragent" and not c.ok and c.fix_hint is not None for c in report_no_wda.checks
    )

    ok_driver, _, _ = build_driver(ios_cfg={"wda_path": str(wda_dir)})
    assert ok_driver.preflight().blocked is False


# ------------------------------------------------------------------ veri silme
def test_clear_data_fails_on_uninstall_error_without_reinstalling(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Veri silmede kaldırma reddedilirse yeniden kurulum ve başlatma çalıştırılmaz."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    phone.calls.clear()
    phone.simctl_rules["uninstall"] = Output(1, "", "Cannot uninstall bundle")

    with pytest.raises(DriverError, match="Cannot uninstall bundle"):
        driver.reset_app_state(ResetLevel.CLEAR_DATA)
    verbs = [call.split()[0] for call in phone.calls]
    assert verbs == ["terminate", "uninstall"]
    assert driver.collect_telemetry().process_alive is False
    driver.teardown()


def test_clear_data_fails_on_reinstall_error_and_invalidates_cached_data_dir(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    tmp_path: Path,
) -> None:
    """Veri silmede yeniden kurulum başarısızsa InstallFailed yükselir ve eski veri dizini temizlenir."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    old_data = tmp_path / "eski-veri"
    old_data.mkdir()
    (old_data / "not.txt").write_text(SECRET, encoding="utf-8")
    phone.data_dir_path = old_data
    assert len(driver.scan_storage((SECRET,)).hits) == 1

    phone.calls.clear()
    phone.simctl_rules["install"] = Output(1, "", "disk dolu")
    with pytest.raises(InstallFailed, match="disk dolu"):
        driver.reset_app_state(ResetLevel.REINSTALL)
    assert not any(call.startswith("launch ") for call in phone.calls)

    phone.simctl_rules["get_app_container"] = Output(1, "", "No such app")
    scan = driver.scan_storage((SECRET,))
    assert scan.supported is True
    assert scan.error is not None
    assert "No such app" in scan.error
    driver.teardown()


def test_clear_data_tolerates_keychain_reset_and_permission_failures(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Anahtarlık sıfırlama ve izin verme hata verse de veri silme akışı yeniden başlatmayı tamamlar."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    driver.drain_notices()
    phone.simctl_rules["keychain"] = Output(1, "", "keychain locked")
    phone.simctl_rules["privacy"] = Output(1, "", "privacy service unavailable")

    driver.reset_app_state(ResetLevel.CLEAR_DATA)
    assert driver.collect_telemetry().process_alive is True
    notices = driver.drain_notices()
    assert any(n["name"] == "permission_grant_failed" for n in notices)
    driver.teardown()


def test_reset_preserves_prior_crash_and_restart_keeps_data_dir(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    tmp_path: Path,
) -> None:
    """Sıfırlamadan önceki çökme olayı kaybolmaz; RESTART kaldırma yapmadan veri dizinini korur."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    data = tmp_path / "veri"
    data.mkdir()
    phone.data_dir_path = data
    driver.scan_storage((SECRET,))

    driver._stream_path("err").write_text(STDERR, encoding="utf-8", newline="\n")
    phone.alive = set()
    phone.calls.clear()
    driver.reset_app_state(ResetLevel.RESTART)
    verbs = [call.split()[0] for call in phone.calls]
    assert verbs == ["terminate", "launch"]
    assert [e.type for e in driver.drain_events()] == [DeviceEventType.CRASH_MANAGED]

    phone.calls.clear()
    driver.scan_storage((SECRET,))
    assert not any(call.startswith("get_app_container") for call in phone.calls)
    driver.teardown()


def test_perform_reset_errors_return_action_failed(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """Desteklenmeyen ya da başarısız RESET aksiyonları istisna sızdırmadan ACTION_FAILED döner."""
    driver, _, _ = build_driver(setup_now=True, launch_now=True)
    for level in ("snapshot", "gecersiz"):
        result = driver.perform(
            Action(action_id="R1", type=ActionType.RESET, params={"level": level}, origin="recovery")
        )
        assert result.ok is False
        assert result.error_code == "ACTION_FAILED"

    phone.simctl_rules["uninstall"] = Output(1, "", "kaldırma reddedildi")
    failed = driver.perform(
        Action(action_id="R2", type=ActionType.RESET, params={"level": "clear_data"}, origin="recovery")
    )
    assert failed.ok is False
    assert failed.error_code == "ACTION_FAILED"
    assert failed.error_detail is not None
    assert "kaldırma reddedildi" in failed.error_detail
    driver.teardown()


# ------------------------------------------------------------------ depolama taraması hataları
def test_storage_scan_disabled_by_config(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
) -> None:
    """storage_scan kapalıyken yetenek bildirilmez ve scan_storage simctl çağırmadan desteklenmez döner."""
    driver, _, _ = build_driver(ios_cfg={"storage_scan": False}, setup_now=True)
    assert Capability.APP_STORAGE_READ not in driver.capabilities()
    phone.calls.clear()
    result = driver.scan_storage((SECRET,))
    assert result.supported is False
    assert result.error is None
    assert phone.calls == []
    driver.teardown()


def test_storage_scan_returns_error_on_data_dir_failure_and_recovers_later(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    tmp_path: Path,
) -> None:
    """Veri klasörü sorgusu hata ya da zaman aşımı verirse StorageScan.error dolar, sonraki çağrı dener."""
    driver, _, _ = build_driver(setup_now=True)
    phone.simctl_rules["get_app_container"] = Output(1, "", "H" * 350)
    first = driver.scan_storage((SECRET,))
    assert first.supported is True
    assert first.error is not None
    assert first.error.startswith("DriverError:")
    assert len(first.error) <= 300

    phone.simctl_rules["get_app_container"] = DriverTimeout("get_app_container zaman aşımı")
    second = driver.scan_storage((SECRET,))
    assert second.supported is True
    assert second.error is not None
    assert second.error.startswith("DriverTimeout:")

    phone.simctl_rules.pop("get_app_container")
    data = tmp_path / "kurtarilan-veri"
    data.mkdir()
    (data / "belge.txt").write_text(f"sır: {SECRET}", encoding="utf-8")
    phone.data_dir_path = data
    recovered = driver.scan_storage((SECRET,))
    assert recovered.error is None
    assert len(recovered.hits) == 1
    driver.teardown()


def test_storage_scan_returns_error_on_os_error_and_before_setup(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Kurulum öncesi çağrı ve disk OSError istisnaları StorageScan.error olarak raporlanır."""
    uninitialized, _, _ = build_driver()
    before_setup = uninitialized.scan_storage((SECRET,))
    assert before_setup.supported is True
    assert before_setup.error is not None
    assert "DriverError:" in before_setup.error

    driver, _, _ = build_driver(setup_now=True)
    data = tmp_path / "disk-hatasi"
    data.mkdir()
    phone.data_dir_path = data

    def broken_scan(*_: Any) -> Any:
        raise PermissionError("erişim engellendi")

    monkeypatch.setattr(module.storage, "scan", broken_scan)
    failed = driver.scan_storage((SECRET,))
    assert failed.supported is True
    assert failed.error == "PermissionError: erişim engellendi"
    driver.teardown()


def test_storage_scan_skips_unreadable_file_and_falls_back_on_corrupt_sqlite(
    build_driver: Callable[..., tuple[IosDriver, Path, Path]],
    phone: ErrorPhone,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Okunamayan dosya atlanır, bozuk SQLite ham metin olarak taranır ve öteki dosyalar bulunur."""
    driver, _, _ = build_driver(setup_now=True)
    data = tmp_path / "karisik-veri"
    docs = data / "Documents"
    docs.mkdir(parents=True)
    second_secret = "AGC-112233-0099-z1"
    (docs / "bozuk.sqlite").write_bytes(b"SQLite format 3\x00bozuk-govde " + SECRET.encode())
    (docs / "okunur.txt").write_text(f"deger={second_secret}", encoding="utf-8")
    locked = docs / "kilitli.txt"
    locked.write_text("okunamaz", encoding="utf-8")
    phone.data_dir_path = data

    original_read_bytes = Path.read_bytes

    def guarded_read_bytes(self: Path) -> bytes:
        if self == locked:
            raise PermissionError("izin yok")
        return original_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", guarded_read_bytes)
    result = driver.scan_storage((SECRET, second_secret))
    assert result.supported is True
    assert result.error is None
    assert {hit.path for hit in result.hits} == {"Documents/bozuk.sqlite", "Documents/okunur.txt"}
    assert all(SECRET not in hit.excerpt and second_secret not in hit.excerpt for hit in result.hits)
    assert any("kilitli.txt" in item and "PermissionError" in item for item in result.skipped)
    driver.teardown()
