"""iOS yardımcı araçlarının hata yolları: simctl, logs, wda ve input (macOS gerekmez)."""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import threading
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.errors import DriverError, DriverTimeout, InstallFailed
from aegis.core.models import (
    Action,
    ActionType,
    Bounds,
    ElementType,
    Locator,
    ResetLevel,
    ScreenState,
    UIElement,
)
from aegis.drivers.base import UNSUPPORTED
from aegis.drivers.ios.input import (
    ACTION_FAILED,
    ELEMENT_NOT_FOUND,
    MAX_RAPID_TAPS,
    TEXT_AFTER_LIMIT,
    InputPerformer,
    swipe_points,
)
from aegis.drivers.ios.logs import MAX_LINES, LogStream, ProcessExit, parse, parse_exit, predicate
from aegis.drivers.ios.simctl import Output, Simctl, Simulator, process_alive, run_command
from aegis.drivers.ios.wda import DOWN, SETTINGS, UP, WdaClient, WdaError, move, pause

_TS = "2026-12-23 04:39:56.500000+0000"


# ------------------------------------------------------------------ sahte yardımcılar
@dataclass(frozen=True)
class RecordedRequest:
    method: str
    path: str
    body: dict[str, Any] | None
    timeout: float | None


class FakeHTTPResponse:
    """`http.client.HTTPResponse` yerine sabit gövde döndüren sahte yanıt."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, amt: int | None = None) -> bytes:
        return self._body if amt is None else self._body[:amt]


class FakeWdaServer:
    """Gerçek ağ açmadan `http.client.HTTPConnection` çağrılarını karşılar."""

    def __init__(
        self,
        replies: Sequence[bytes | Exception] = (),
        handler: Callable[[str, str, dict[str, Any] | None], bytes | Exception] | None = None,
    ) -> None:
        self._replies: deque[bytes | Exception] = deque(replies)
        self._handler = handler
        self.calls: list[RecordedRequest] = []
        self.opened = 0
        self.closed = 0

    def connect(self, host: str, port: int, timeout: float | None = None) -> FakeHTTPConnection:
        self.opened += 1
        return FakeHTTPConnection(self, host, port, timeout)

    def reply(self, method: str, path: str, body: dict[str, Any] | None) -> bytes:
        outcome = self._handler(method, path, body) if self._handler is not None else self._replies.popleft()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeHTTPConnection:
    """Tek isteklik sahte `HTTPConnection`; kapanıp kapanmadığını sayar."""

    def __init__(self, server: FakeWdaServer, host: str, port: int, timeout: float | None) -> None:
        self._server = server
        self.host = host
        self.port = port
        self.timeout = timeout
        self._pending: RecordedRequest | None = None
        self._closed = False

    def request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        decoded: dict[str, Any] | None = None
        if body is not None:
            decoded = json.loads(body.decode("utf-8"))
        req = RecordedRequest(method=method, path=path, body=decoded, timeout=self.timeout)
        self._pending = req
        self._server.calls.append(req)

    def getresponse(self) -> FakeHTTPResponse:
        assert self._pending is not None
        raw = self._server.reply(self._pending.method, self._pending.path, self._pending.body)
        return FakeHTTPResponse(raw)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._server.closed += 1


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload).encode("utf-8")


def _install_wda_server(
    monkeypatch: pytest.MonkeyPatch,
    replies: Sequence[bytes | Exception] = (),
    handler: Callable[[str, str, dict[str, Any] | None], bytes | Exception] | None = None,
) -> tuple[WdaClient, FakeWdaServer]:
    server = FakeWdaServer(replies=replies, handler=handler)
    monkeypatch.setattr(http.client, "HTTPConnection", server.connect)
    return WdaClient(port=8100, timeout_s=30.0), server


class ControlledStdout:
    """Satır, olay ve istisna adımlarını sırayla oynatan sahte süreç çıktısı."""

    def __init__(
        self,
        steps: Sequence[str | Callable[[], Any] | Exception],
        on_finish: Callable[[], None] | None = None,
    ) -> None:
        self._steps = list(steps)
        self._on_finish = on_finish
        self.finished = threading.Event()

    def __iter__(self) -> Iterator[str]:
        try:
            for step in self._steps:
                if isinstance(step, Exception):
                    raise step
                if callable(step):
                    step()
                else:
                    yield step
        finally:
            if self._on_finish is not None:
                self._on_finish()
            self.finished.set()


class FakeLogProcess:
    """`LogStream` için sahte `subprocess.Popen` süreci."""

    def __init__(
        self,
        steps: Sequence[str | Callable[[], Any] | Exception],
        exit_code_on_eof: int | None = 0,
        wait_timeout: bool = False,
    ) -> None:
        self.returncode: int | None = None
        self._exit_code_on_eof = exit_code_on_eof
        self._wait_timeout = wait_timeout
        self.terminated = 0
        self.killed = 0
        self.stdout = ControlledStdout(steps, on_finish=self._finish)

    def _finish(self) -> None:
        if self.returncode is None and self._exit_code_on_eof is not None:
            self.returncode = self._exit_code_on_eof

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated += 1

    def wait(self, timeout: float | None = None) -> int:
        if self._wait_timeout:
            raise subprocess.TimeoutExpired(cmd=["xcrun"], timeout=timeout or 5)
        self.returncode = 0
        return 0

    def kill(self) -> None:
        self.killed += 1
        self.returncode = -9


def _ndjson_line(
    message: str,
    *,
    timestamp: str = _TS,
    pid: int = 321,
    category: str = "app",
    subsystem: str = "",
    image: str = "/sim/Notlar.app/Notlar",
) -> str:
    return (
        json.dumps(
            {
                "timestamp": timestamp,
                "processID": pid,
                "category": category,
                "subsystem": subsystem,
                "eventMessage": message,
                "processImagePath": image,
            }
        )
        + "\n"
    )


class FakeHost:
    """`InputPerformer` için sahte sürücü konağı (`Host` protokolü)."""

    def __init__(self, wda: WdaClient, size: tuple[int, int] = (400, 800)) -> None:
        self.wda = wda
        self.back_button: Bounds | None = None
        self.bar_bottom = 60
        self.keyboard = False
        self.max_text_chars = 2000
        self.size = size
        self.clock = FakeClock()
        self.launch_error: Exception | None = None
        self.reset_error: Exception | None = None
        self.open_url_error: Exception | None = None
        self.launched = 0
        self.resets: list[ResetLevel] = []
        self.opened_urls: list[str] = []

    def screen_size(self) -> tuple[int, int]:
        return self.size

    def now(self) -> float:
        return self.clock.now()

    def sleep(self, seconds: float) -> None:
        self.clock.sleep(seconds)

    def launch(self) -> None:
        self.launched += 1
        if self.launch_error is not None:
            raise self.launch_error

    def foreground(self) -> dict[str, Any]:
        return {"method": "activate"}

    def open_url(self, url: str) -> dict[str, Any]:
        self.opened_urls.append(url)
        if self.open_url_error is not None:
            raise self.open_url_error
        return {"method": "openurl"}

    def reset_app_state(self, level: ResetLevel) -> None:
        self.resets.append(level)
        if self.reset_error is not None:
            raise self.reset_error


def _element(
    rid: str,
    bounds: Bounds,
    *,
    kind: ElementType = ElementType.BUTTON,
    clickable: bool = False,
    editable: bool = False,
    password: bool = False,
    text: str = "",
    hint: str = "",
) -> UIElement:
    locator = Locator(
        resource_id=rid,
        class_name="XCUIElementTypeTextField" if editable else "XCUIElementTypeButton",
        structural_path=f"0/{rid}",
        bounds=bounds,
    )
    return UIElement(
        element_id=f"id-{rid}",
        element_type=kind,
        text=text,
        hint=hint,
        bounds=bounds,
        clickable=clickable,
        editable=editable,
        password=password,
        locator=locator,
    )


def _screen(elements: Sequence[UIElement], *, is_target_app: bool = True) -> ScreenState:
    return ScreenState(
        screen_hash="h1",
        abstraction_level=1,
        foreground_app="test.app" if is_target_app else "com.apple.springboard",
        is_target_app=is_target_app,
        elements=tuple(elements),
        captured_at=0.0,
    )


def _action(
    kind: ActionType,
    *,
    target: Locator | None = None,
    payload: str | None = None,
    params: dict[str, Any] | None = None,
) -> Action:
    return Action(
        action_id="A1",
        type=kind,
        target=target,
        payload=payload,
        params=params or {},
        origin="explorer",
    )


# ------------------------------------------------------------------ simctl.py
def test_run_command_timeout_raises_driver_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Süresi dolan alt süreç `DriverTimeout` üretir ve komut önekini içerir."""

    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(DriverTimeout, match=r"xcrun simctl bootstatus U1.*12 sn"):
        run_command(["xcrun", "simctl", "bootstatus", "U1", "-b"], timeout_s=12)


def test_run_command_missing_binary_raises_driver_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Çalıştırılamayan ikili (`OSError`) `DriverError` olarak bildirilir."""

    def fake_run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("xcrun bulunamadı")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(DriverError, match="xcrun çalıştırılamadı"):
        run_command(["xcrun", "simctl", "list"], timeout_s=5)


def test_run_command_merges_env_and_preserves_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ek ortam değişkenleri mevcut ortamla birleşir; `env=None` korunur."""
    seen_envs: list[dict[str, str] | None] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen_envs.append(kwargs["env"])
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setenv("AEGIS_EXISTING_ENV", "kalir")

    first = run_command(["xcrun", "simctl", "help"], timeout_s=5)
    second = run_command(["xcrun", "simctl", "launch"], timeout_s=5, env={"SIMCTL_CHILD_X": "1"})

    assert first == Output(0, "ok\n", "")
    assert second.rc == 0
    assert seen_envs[0] is None
    assert seen_envs[1] is not None
    assert seen_envs[1]["AEGIS_EXISTING_ENV"] == "kalir"
    assert seen_envs[1]["SIMCTL_CHILD_X"] == "1"


def test_process_alive_interprets_os_kill_outcomes(monkeypatch: pytest.MonkeyPatch) -> None:
    """`process_alive` eksik süreçte `False`, izin hatasında `True` döner."""
    outcomes: list[Exception | None] = [None, ProcessLookupError("yok"), PermissionError("izin yok")]

    def fake_kill(pid: int, sig: int) -> None:
        outcome = outcomes.pop(0)
        if outcome is not None:
            raise outcome

    monkeypatch.setattr(os, "kill", fake_kill)
    assert process_alive(100) is True
    assert process_alive(101) is False
    assert process_alive(102) is True


@pytest.mark.parametrize("raw", ["", "   \n", "{yarım json", "düz metin hata"])
def test_simctl_list_malformed_or_empty_json_raises_driver_error(raw: str) -> None:
    """`simctl list -j` boş ya da bozuk JSON döndüğünde `DriverError` fırlatır."""
    simctl = Simctl(lambda argv, timeout_s, env: Output(0, raw))
    with pytest.raises(DriverError, match="okunamadı"):
        simctl.devices()
    with pytest.raises(DriverError, match="okunamadı"):
        simctl.pick_iphone()


@pytest.mark.parametrize("raw", ["[]", "null", '{"devices": {}}', '{"devices": null}'])
def test_simctl_list_non_dict_or_empty_returns_empty_devices(raw: str) -> None:
    """Sözlük olmayan ya da boş cihaz listesi `devices()` için boş liste üretir."""
    simctl = Simctl(lambda argv, timeout_s, env: Output(0, raw))
    assert simctl.devices() == []
    with pytest.raises(DriverError, match="çalışma zamanı kurulu değil"):
        simctl.pick_iphone()


def test_simctl_devices_parses_multiple_runtimes() -> None:
    """`devices()` birden çok çalışma zamanındaki simülatörleri eksiksiz okur."""
    payload = {
        "devices": {
            "com.apple.CoreSimulator.SimRuntime.iOS-18-0": [
                {"udid": "U-1", "name": "iPhone 16", "state": "Shutdown"}
            ],
            "com.apple.CoreSimulator.SimRuntime.iOS-26-2": [
                {"udid": "U-2", "name": "aegis-K1", "state": "Booted"}
            ],
        }
    }
    simctl = Simctl(lambda argv, timeout_s, env: Output(0, json.dumps(payload)))
    assert simctl.devices() == [
        Simulator("U-1", "iPhone 16", "Shutdown", "com.apple.CoreSimulator.SimRuntime.iOS-18-0"),
        Simulator("U-2", "aegis-K1", "Booted", "com.apple.CoreSimulator.SimRuntime.iOS-26-2"),
    ]


def test_simctl_call_falls_back_to_stdout_and_truncates_error() -> None:
    """`stderr` boşsa hata iletisi `stdout`'un son 400 karakterinden alınır; `check=False` yutar."""
    long_stdout = "ON_" + ("x" * 450) + "_SON"
    simctl = Simctl(lambda argv, timeout_s, env: Output(17, long_stdout, ""))

    out = simctl.call("status", check=False)
    assert out.rc == 17

    with pytest.raises(DriverError) as caught:
        simctl.call("status")
    message = str(caught.value)
    assert "simctl status başarısız (17)" in message
    assert "_SON" in message
    assert "ON_" not in message


@pytest.mark.parametrize("stdout", ["", "   \n", "test.app: started", "pid yok"])
def test_simctl_launch_without_pid_raises_driver_error(stdout: str) -> None:
    """`launch()` çıktısında süreç numarası yoksa `DriverError` fırlatır."""
    simctl = Simctl(lambda argv, timeout_s, env: Output(0, stdout))
    simctl.udid = "U-1"
    with pytest.raises(DriverError, match="süreç numarası okunamadı"):
        simctl.launch("test.app")


def test_simctl_delete_ignores_shutdown_error_and_raises_on_delete_error() -> None:
    """`delete()` zaten kapalı simülatörde `shutdown` hatasını yutar, silme hatasını iletir."""
    responses = deque([Output(149, "", "already shutdown"), Output(0, "")])
    simctl = Simctl(lambda argv, timeout_s, env: responses.popleft())
    simctl.delete("U-1")

    failing = deque([Output(149, "", "already shutdown"), Output(1, "", "kilitli simülatör")])
    simctl_fail = Simctl(lambda argv, timeout_s, env: failing.popleft())
    with pytest.raises(DriverError, match="kilitli simülatör"):
        simctl_fail.delete("U-2")


def test_simctl_install_failure_uses_stdout_when_stderr_empty(tmp_path: Path) -> None:
    """Kurulum hatasında `stderr` boşsa `InstallFailed` iletisi `stdout`'tan alınır."""
    simctl = Simctl(lambda argv, timeout_s, env: Output(1, "geçersiz paket imzası", ""))
    simctl.udid = "U-1"
    with pytest.raises(InstallFailed, match="geçersiz paket imzası"):
        simctl.install(tmp_path / "Deney.app")


# ------------------------------------------------------------------ logs.py
@pytest.mark.parametrize(
    "line",
    [
        "",
        "   ",
        '{"timestamp": "2026-12-23',
        '{"eventMessage": "zaman damgası yok"}',
        '{"timestamp": 12345, "eventMessage": "tip hatalı"}',
        '{"timestamp": "2026-12-23 04:39:56.500000+0000", "processID": "abc"}',
    ],
)
def test_log_parse_rejects_empty_truncated_and_wrong_type_json(line: str) -> None:
    """Boş, yarım ya da alan tipi bozuk günlük satırları `None` olarak elenir."""
    assert parse(line) is None


def test_log_parse_handles_tag_fallback_and_timezone_offset() -> None:
    """Etiket `category → subsystem` sırasını izler; saat dilimi UTC epoch'a çevrilir."""
    # 2026-12-23 07:39:56.500000+0300 == 2026-12-23 04:39:56.500000 UTC == 1798000796.5
    with_category = parse(
        _ndjson_line(
            "merhaba",
            timestamp="2026-12-23 07:39:56.500000+0300",
            pid=77,
            category="ag",
            subsystem="com.ornek",
        )
    )
    with_subsystem = parse(_ndjson_line("yedek", category="", subsystem="com.ornek.alt"))

    assert with_category is not None
    assert with_category.wall == pytest.approx(1798000796.5)
    assert with_category.pid == 77
    assert with_category.tag == "ag"
    assert with_category.system is False
    assert with_subsystem is not None
    assert with_subsystem.tag == "com.ornek.alt"


def test_parse_exit_and_predicate_edge_cases() -> None:
    """Çok sözcüklü kapanış alanı, parantezsiz kod ve ters eğik çizgi kaçışı desteklenir."""
    msg = (
        "[app<test.app>:908] Process exited: "
        "<RBSProcessExitContext| status:<RBSProcessExitStatus| domain:os reason(2) code:0>>."
    )
    assert parse_exit(msg) == ProcessExit(pid=908, domain="os reason", code="0")
    expr = predicate(r"A\"B.app", r'com."test"\app')
    assert r"/A\\\"B.app/" in expr
    assert r"[app<com.\"test\"\\app>:" in expr


def test_log_stream_filters_noise_and_drains_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """`LogStream` başlangıçta pasiftir; gürültü, bozuk JSON ve boş mesajları süzerek tek kez boşaltır."""
    proc = FakeLogProcess(
        [
            "Filtering the log data using ...\n",
            "{bozuk ndjson\n",
            _ndjson_line(""),
            _ndjson_line("ilk satır"),
            _ndjson_line("ikinci satır"),
        ]
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: proc)

    stream = LogStream("U-1", "Notlar.app", "test.app")
    assert stream.alive is False
    assert stream.drain() == []
    stream.stop()

    stream.start()
    assert proc.stdout.finished.wait(timeout=5.0)
    drained = stream.drain()
    assert [item.text for item in drained] == ["ilk satır", "ikinci satır"]
    assert stream.drain() == []


def test_log_stream_preserves_lines_when_process_dies_mid_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Akış ortasında ölen log sürecinde önceki satırlar kaybolmaz; yeniden başlatma çalışır."""
    first_buffered = threading.Event()
    kill_now = threading.Event()
    first_proc = FakeLogProcess(
        [
            _ndjson_line("canlıyken gelen"),
            first_buffered.set,
            lambda: kill_now.wait(timeout=5.0),
            _ndjson_line("ölmeden hemen önce"),
        ],
        exit_code_on_eof=-9,
    )
    second_proc = FakeLogProcess([_ndjson_line("yeniden başlatıldı")], exit_code_on_eof=None)
    spawned = deque([first_proc, second_proc])
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: spawned.popleft())

    stream = LogStream("U-1", "Notlar.app", "test.app")
    stream.start()
    assert first_buffered.wait(timeout=5.0)
    assert stream.alive is True
    assert [item.text for item in stream.drain()] == ["canlıyken gelen"]

    kill_now.set()
    assert first_proc.stdout.finished.wait(timeout=5.0)
    assert stream.alive is False
    assert [item.text for item in stream.drain()] == ["ölmeden hemen önce"]

    stream.start()
    assert second_proc.stdout.finished.wait(timeout=5.0)
    assert stream.alive is True
    assert [item.text for item in stream.drain()] == ["yeniden başlatıldı"]


def test_log_stream_survives_broken_pipe_mid_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    """Boru akış ortasında `OSError` ile kopsa da okuyucu çökmez ve önceki satır okunur."""
    proc = FakeLogProcess(
        [_ndjson_line("kopmadan önce"), OSError("broken pipe")],
        exit_code_on_eof=1,
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: proc)

    stream = LogStream("U-1", "Notlar.app", "test.app")
    stream.start()
    assert proc.stdout.finished.wait(timeout=5.0)
    assert stream.alive is False
    assert [item.text for item in stream.drain()] == ["kopmadan önce"]


def test_log_stream_caps_buffer_at_max_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    """Boşaltılmayan günlük akışı en fazla `MAX_LINES` yeni satırı saklar."""
    overflow = 25
    total = MAX_LINES + overflow
    proc = FakeLogProcess([_ndjson_line(f"satir-{i}") for i in range(total)])
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: proc)

    stream = LogStream("U-1", "Notlar.app", "test.app")
    stream.start()
    assert proc.stdout.finished.wait(timeout=5.0)
    drained = stream.drain()
    assert len(drained) == MAX_LINES
    assert drained[0].text == f"satir-{overflow}"
    assert drained[-1].text == f"satir-{total - 1}"


def test_log_stream_stop_kills_unresponsive_process_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Zaman aşımında `stop()` süreci `kill()` ile bitirir ve yinelenebilir."""
    proc = FakeLogProcess([], exit_code_on_eof=None, wait_timeout=True)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: proc)

    stream = LogStream("U-1", "Notlar.app", "test.app")
    stream.start()
    assert proc.stdout.finished.wait(timeout=5.0)
    assert stream.alive is True

    stream.stop()
    stream.stop()
    assert stream.alive is False
    assert proc.terminated == 1
    assert proc.killed == 1


# ------------------------------------------------------------------ wda.py
def test_wda_request_timeout_raises_driver_timeout_and_closes_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Zaman aşımı `DriverTimeout` üretir ve HTTP bağlantısı sızmadan kapanır."""
    client, server = _install_wda_server(monkeypatch, replies=[TimeoutError("süre doldu")])
    with pytest.raises(DriverTimeout, match=r"15 sn.*/source\?format=json"):
        client.request("GET", "/source?format=json", timeout_s=15)
    assert server.opened == 1
    assert server.closed == 1


@pytest.mark.parametrize(
    ("exc", "expected_name"),
    [
        (ConnectionRefusedError("bağlantı reddedildi"), "ConnectionRefusedError"),
        (http.client.RemoteDisconnected("sunucu koptu"), "RemoteDisconnected"),
        (http.client.BadStatusLine("HTTP/0"), "BadStatusLine"),
    ],
)
def test_wda_request_network_and_http_errors_raise_driver_error(
    monkeypatch: pytest.MonkeyPatch, exc: Exception, expected_name: str
) -> None:
    """Ağ ve HTTP protokol hataları `DriverError`'a çevrilir ve bağlantı kapanır."""
    client, server = _install_wda_server(monkeypatch, replies=[exc])
    with pytest.raises(DriverError, match=expected_name) as caught:
        client.request("GET", "/status")
    assert not isinstance(caught.value, DriverTimeout)
    assert server.closed == server.opened


@pytest.mark.parametrize("raw", [b"", b"<html>502 Bad Gateway</html>", b'{"value":'])
def test_wda_request_malformed_or_empty_body_raises_driver_error(
    monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> None:
    """Boş ya da bozuk JSON yanıtı `DriverError` üretir."""
    client, server = _install_wda_server(monkeypatch, replies=[raw])
    with pytest.raises(DriverError, match=r"yanıtı okunamadı: /status"):
        client.request("GET", "/status")
    assert server.closed == server.opened


def test_wda_ready_returns_false_on_timeout_network_malformed_and_wda_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`ready()` yalnızca temiz `/status` yanıtında `True`, tüm sürücü hatalarında `False` döner."""
    client, _ = _install_wda_server(
        monkeypatch,
        replies=[
            _json_bytes({"value": {"ready": True}}),
            TimeoutError("yavaş"),
            ConnectionRefusedError("kapalı"),
            b"",
            _json_bytes({"value": {"error": "unknown error", "message": "meşgul"}}),
        ],
    )
    assert client.ready() is True
    assert client.ready() is False
    assert client.ready() is False
    assert client.ready() is False
    assert client.ready() is False


def test_wda_open_session_sets_settings_and_closed_session_raises_wda_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """W3C oturum açılır, ayarlar uygulanır; kapanan oturum `WdaError(invalid session id)` verir."""
    long_msg = "oturum kapandı " + ("z" * 600)
    client, server = _install_wda_server(
        monkeypatch,
        replies=[
            _json_bytes({"value": {"sessionId": "S-42"}}),
            _json_bytes({"value": None}),
            _json_bytes({"value": {"error": "invalid session id", "message": long_msg}}),
        ],
    )
    client.open_session()
    assert client.session == "S-42"
    assert server.calls[1].path == "/session/S-42/appium/settings"
    assert server.calls[1].body == {"settings": SETTINGS}

    with pytest.raises(WdaError) as caught:
        client.tap(10, 20)
    assert caught.value.code == "invalid session id"
    assert len(str(caught.value)) == 500


def test_wda_open_session_supports_legacy_id_and_rejects_missing_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kök `sessionId` kabul edilir; oturum kimliği boş gelirse `DriverError` fırlatılır."""
    client, _ = _install_wda_server(
        monkeypatch,
        replies=[
            _json_bytes({"sessionId": "LEGACY-7", "value": {}}),
            _json_bytes({"value": None}),
            _json_bytes({"value": {}}),
        ],
    )
    client.open_session()
    assert client.session == "LEGACY-7"

    with pytest.raises(DriverError, match="oturumu açılamadı"):
        client.open_session()


@pytest.mark.parametrize("raw", [b"null", b"[]"])
def test_wda_open_session_non_object_json_raises_driver_error(
    monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> None:
    """`POST /session` sözlük olmayan JSON döndüğünde `AttributeError` değil `DriverError` vermelidir."""
    client, _ = _install_wda_server(monkeypatch, replies=[raw])
    with pytest.raises(DriverError, match="oturumu açılamadı"):
        client.open_session()


@pytest.mark.parametrize(
    "raw",
    [_json_bytes({"value": None}), _json_bytes({"value": ""}), b'{"value": []}'],
)
def test_wda_source_empty_or_non_dict_raises_driver_error(
    monkeypatch: pytest.MonkeyPatch, raw: bytes
) -> None:
    """Ekran ağacı sözlük değilse `source()` `DriverError` fırlatır."""
    client, _ = _install_wda_server(monkeypatch, replies=[raw])
    with pytest.raises(DriverError, match="ekran ağacı boş geldi"):
        client.source()


def test_wda_active_app_and_screenshot_handle_empty_and_invalid_pid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`active_app()` boş çıktı ve pozitif olmayan PID'leri eler; `screenshot()` boşta `""` döner."""
    client, _ = _install_wda_server(
        monkeypatch,
        replies=[
            _json_bytes({"value": None}),
            _json_bytes({"value": {"bundleId": "a.b", "pid": 0}}),
            _json_bytes({"value": {"bundleId": "a.b", "pid": -3}}),
            _json_bytes({"value": {"bundleId": "a.b", "pid": "42"}}),
            _json_bytes({"value": {"bundleId": "a.b", "pid": 42}}),
            _json_bytes({"value": None}),
            _json_bytes({"value": "iVBORw=="}),
        ],
    )
    assert client.active_app() == ("", None)
    assert client.active_app() == ("a.b", None)
    assert client.active_app() == ("a.b", None)
    assert client.active_app() == ("a.b", None)
    assert client.active_app() == ("a.b", 42)
    assert client.screenshot() == ""
    assert client.screenshot() == "iVBORw=="


def test_wda_focused_and_element_bounds_handle_wda_errors_and_bad_geometry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`focused()` ve `element_bounds()` WDA/biçim hatalarında `None` döner, ağ zaman aşımını iletir."""
    client, _ = _install_wda_server(
        monkeypatch,
        replies=[
            _json_bytes({"value": {"element-6066-11e4-a52e-4f735466cecf": "EL-9"}}),
            _json_bytes({"value": {}}),
            _json_bytes({"value": {"error": "no such element", "message": "odak yok"}}),
            TimeoutError("odak zaman aşımı"),
            _json_bytes({"value": {"x": 10.4, "y": 20.6, "width": 100.2, "height": 50.4}}),
            _json_bytes({"value": {"x": 10}}),
            _json_bytes({"value": {"x": "bozuk", "y": 0, "width": 10, "height": 10}}),
            b'{"value": {"x": Infinity, "y": 0, "width": 10, "height": 10}}',
            b'{"value": {"x": NaN, "y": 0, "width": 10, "height": 10}}',
            _json_bytes({"value": {"error": "stale element reference", "message": "eski"}}),
            TimeoutError("rect zaman aşımı"),
        ],
    )
    client.session = "S1"

    assert client.focused() == "EL-9"
    assert client.focused() is None
    assert client.focused() is None
    with pytest.raises(DriverTimeout):
        client.focused()

    assert client.element_bounds("EL-9") == Bounds(x1=10, y1=21, x2=111, y2=71)
    assert client.element_bounds("EL-9") is None
    assert client.element_bounds("EL-9") is None
    assert client.element_bounds("EL-9") is None
    assert client.element_bounds("EL-9") is None
    assert client.element_bounds("EL-9") is None
    with pytest.raises(DriverTimeout):
        client.element_bounds("EL-9")


# ------------------------------------------------------------------ input.py
def test_input_perform_contains_timeout_closed_session_and_truncates_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`InputPerformer` zaman aşımı ve kapanan oturum hatalarını sızdırmaz, detayı 500 karaktere keser."""
    long_error = "oturum düştü " + ("x" * 600)
    client, _ = _install_wda_server(
        monkeypatch,
        replies=[
            TimeoutError("dokunma tıkandı"),
            _json_bytes({"value": {"error": "invalid session id", "message": long_error}}),
        ],
    )
    client.session = "S1"
    host = FakeHost(client)
    performer = InputPerformer(host)
    btn = _element("btn", Bounds(x1=10, y1=100, x2=110, y2=150), clickable=True)
    scr = _screen([btn])

    timed_out = performer.perform(_action(ActionType.TAP, target=btn.locator), scr)
    closed = performer.perform(_action(ActionType.SWIPE, params={"direction": "up"}), scr)

    assert timed_out.ok is False
    assert timed_out.error_code == ACTION_FAILED
    assert timed_out.error_detail is not None
    assert "DriverTimeout" in timed_out.error_detail

    assert closed.ok is False
    assert closed.error_code == ACTION_FAILED
    assert closed.error_detail is not None
    assert "invalid session id" in closed.error_detail
    assert len(closed.error_detail) == 500


def test_input_perform_rejects_invalid_params_without_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hatalı aksiyon parametreleri `ValueError`/`TypeError` sızdırmaz, `ACTION_FAILED` döner."""
    client, _ = _install_wda_server(monkeypatch)
    performer = InputPerformer(FakeHost(client))
    btn = _element("btn", Bounds(x1=10, y1=100, x2=110, y2=150), clickable=True)
    scr = _screen([btn])

    bad_actions = [
        _action(ActionType.WAIT, params={"ms": "gecersiz"}),
        _action(ActionType.RESET, params={"level": "bilinmeyen"}),
        _action(ActionType.SWIPE, params={"x1": "x", "y1": 0, "x2": 10, "y2": 10}),
        _action(ActionType.RAPID_TAP, target=btn.locator, params={"count": "iki"}),
    ]
    for act in bad_actions:
        result = performer.perform(act, scr)
        assert result.ok is False
        assert result.error_code == ACTION_FAILED


@pytest.mark.parametrize("kind", [ActionType.KEY, ActionType.START_COMPONENT])
def test_input_unsupported_actions_return_unsupported(
    monkeypatch: pytest.MonkeyPatch, kind: ActionType
) -> None:
    """Desteklenmeyen aksiyon türleri `UNSUPPORTED` koduyla reddedilir."""
    client, _ = _install_wda_server(monkeypatch)
    performer = InputPerformer(FakeHost(client))
    result = performer.perform(_action(kind), _screen([]))
    assert result.ok is False
    assert result.error_code == UNSUPPORTED


def test_input_password_empty_hint_truncation_and_session_error_on_newline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Parola geri okunmaz, boş alanda ipucu elenir, uzun metin kesilir, oturum hatası yutulmaz."""
    readback: dict[str, bytes] = {"value": _json_bytes({"value": "Arama"})}

    def handle(method: str, path: str, body: dict[str, Any] | None) -> bytes:
        if path.endswith("/element/active"):
            return _json_bytes({"value": {"ELEMENT": "F1"}})
        if path.endswith("/rect"):
            return _json_bytes({"value": {"x": 20, "y": 100, "width": 340, "height": 40}})
        if path.endswith("/attribute/value"):
            return readback["value"]
        return _json_bytes({"value": None})

    client, server = _install_wda_server(monkeypatch, handler=handle)
    client.session = "S1"
    performer = InputPerformer(FakeHost(client))
    pw = _element(
        "parola",
        Bounds(x1=20, y1=100, x2=360, y2=140),
        kind=ElementType.INPUT,
        editable=True,
        password=True,
    )
    search = _element(
        "arama",
        Bounds(x1=20, y1=100, x2=360, y2=140),
        kind=ElementType.INPUT,
        editable=True,
        hint="Arama",
    )

    pw_res = performer.perform(
        _action(ActionType.INPUT_TEXT, target=pw.locator, payload="sifre"), _screen([pw])
    )
    assert pw_res.ok is True
    assert pw_res.text_after is None
    assert "text_after_length" not in pw_res.achieved
    assert not any(call.path.endswith("/attribute/value") for call in server.calls)

    server.calls.clear()
    empty_res = performer.perform(
        _action(ActionType.INPUT_TEXT, target=search.locator, payload=""), _screen([search])
    )
    assert empty_res.ok is True
    assert empty_res.text_after == ""
    assert empty_res.achieved["text_after_length"] == 0
    assert not any(call.path.endswith("/value") and "attribute" not in call.path for call in server.calls)

    readback["value"] = _json_bytes({"value": "a" * 4500})
    long_res = performer.perform(
        _action(ActionType.INPUT_TEXT, target=search.locator, payload="uzun"), _screen([search])
    )
    assert long_res.ok is True
    assert long_res.text_after is not None
    assert len(long_res.text_after) == TEXT_AFTER_LIMIT
    assert long_res.achieved["text_after_length"] == 4500

    readback["value"] = _json_bytes({"value": {"error": "invalid session id", "message": "kapandı"}})
    closed_res = performer.perform(
        _action(ActionType.INPUT_TEXT, target=search.locator, payload="bir\niki"), _screen([search])
    )
    assert closed_res.ok is False
    assert closed_res.error_code == ACTION_FAILED
    assert closed_res.error_detail is not None
    assert "invalid session id" in closed_res.error_detail


def test_input_clear_text_succeeds_and_fails_when_focus_never_arrives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`CLEAR_TEXT` odak gelince alanı temizler; hiç odaklanmazsa `ACTION_FAILED` döner."""
    focused_reply: dict[str, bytes] = {"active": _json_bytes({"value": {"ELEMENT": "F1"}})}

    def handle(method: str, path: str, body: dict[str, Any] | None) -> bytes:
        if path.endswith("/element/active"):
            return focused_reply["active"]
        if path.endswith("/rect"):
            return _json_bytes({"value": {"x": 20, "y": 200, "width": 340, "height": 40}})
        return _json_bytes({"value": None})

    client, server = _install_wda_server(monkeypatch, handler=handle)
    client.session = "S1"
    performer = InputPerformer(FakeHost(client))
    field = _element("not", Bounds(x1=20, y1=200, x2=360, y2=240), kind=ElementType.INPUT, editable=True)
    scr = _screen([field])

    ok_res = performer.perform(_action(ActionType.CLEAR_TEXT, target=field.locator), scr)
    assert ok_res.ok is True
    assert any(call.path == "/session/S1/element/F1/clear" for call in server.calls)

    focused_reply["active"] = _json_bytes({"value": {"error": "no such element", "message": "odak yok"}})
    fail_res = performer.perform(_action(ActionType.CLEAR_TEXT, target=field.locator), scr)
    assert fail_res.ok is False
    assert fail_res.error_code == ACTION_FAILED
    assert fail_res.error_detail is not None
    assert "odaklanmadı" in fail_res.error_detail


def test_input_tap_blank_skips_when_upper_half_is_covered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ekranın üst yarısı tıklanabilir öğelerle kaplıysa klavye kapatmak için öğeye dokunulmaz."""

    def handle(method: str, path: str, body: dict[str, Any] | None) -> bytes:
        if path.endswith("/element/active"):
            return _json_bytes({"value": {"ELEMENT": "F1"}})
        if path.endswith("/rect"):
            return _json_bytes({"value": {"x": 0, "y": 500, "width": 400, "height": 40}})
        return _json_bytes({"value": None})

    client, server = _install_wda_server(monkeypatch, handler=handle)
    client.session = "S1"
    performer = InputPerformer(FakeHost(client, size=(400, 800)))
    cover = _element("kapak", Bounds(x1=0, y1=0, x2=400, y2=450), clickable=True)
    field = _element("not", Bounds(x1=0, y1=500, x2=400, y2=540), kind=ElementType.INPUT, editable=True)

    result = performer.perform(_action(ActionType.CLEAR_TEXT, target=field.locator), _screen([cover, field]))
    assert result.ok is True
    taps = [call.body for call in server.calls if call.path == "/session/S1/wda/tap"]
    assert taps == [{"x": 200, "y": 520}]


def test_input_rapid_tap_clamps_count_long_press_duration_and_tap_rotate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hızlı dokunma sayıyı `[1, 100]` aralığına kırpar; uzun basma ve dokun-döndür doğru çalışır."""
    client, server = _install_wda_server(monkeypatch, handler=lambda m, p, b: _json_bytes({"value": None}))
    client.session = "S1"
    performer = InputPerformer(FakeHost(client, size=(400, 800)))
    btn = _element("btn", Bounds(x1=100, y1=200, x2=200, y2=260), clickable=True)
    scr = _screen([btn])

    low = performer.perform(
        _action(ActionType.RAPID_TAP, target=btn.locator, params={"count": 0, "interval_ms": 10}), scr
    )
    high = performer.perform(
        _action(ActionType.RAPID_TAP, target=btn.locator, params={"count": 250, "interval_ms": 50}), scr
    )
    hold = performer.perform(
        _action(ActionType.LONG_PRESS, target=btn.locator, params={"duration_s": 1.2}), scr
    )
    tap_rot = performer.perform(
        _action(ActionType.TAP, target=btn.locator, params={"rotate_after_ms": 0}), scr
    )

    assert low.ok is True
    assert low.achieved["count"] == 1
    assert low.achieved["method"] == "w3c_sequence"
    assert high.ok is True
    assert high.achieved["count"] == MAX_RAPID_TAPS

    action_calls = [call.body for call in server.calls if call.path == "/session/S1/actions"]
    assert action_calls[2] is not None
    hold_steps = action_calls[2]["actions"][0]["actions"]
    assert hold_steps == [move(150, 230), DOWN, pause(1200), UP]
    assert hold.ok is True

    assert tap_rot.ok is True
    assert tap_rot.achieved["orientation"] == "landscape"


def test_input_swipe_and_scroll_points_and_missing_scroll_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """Kaydırma yönleri el hesabıyla eşleşir; geçersiz kaydırma hedefi `ELEMENT_NOT_FOUND` döner."""
    region = Bounds(x1=0, y1=0, x2=400, y2=800)
    assert swipe_points(region, "up") == (200, 720, 200, 80)
    assert swipe_points(region, "down") == (200, 80, 200, 720)
    assert swipe_points(region, "left") == (360, 400, 40, 400)
    assert swipe_points(region, "right") == (40, 400, 360, 400)

    client, _ = _install_wda_server(monkeypatch, handler=lambda m, p, b: _json_bytes({"value": None}))
    client.session = "S1"
    performer = InputPerformer(FakeHost(client, size=(400, 800)))
    box = _element("liste", Bounds(x1=100, y1=200, x2=300, y2=600), kind=ElementType.LIST)
    scr = _screen([box])

    explicit = performer.perform(
        _action(ActionType.SWIPE, params={"x1": 10, "y1": 20, "x2": 300, "y2": 400}), scr
    )
    scoped = performer.perform(
        _action(ActionType.SCROLL, target=box.locator, params={"direction": "forward"}), scr
    )
    missing_loc = Locator(
        resource_id="yok",
        class_name="XCUIElementTypeTable",
        structural_path="9/9",
        bounds=Bounds(x1=0, y1=0, x2=0, y2=0),
    )
    missing = performer.perform(_action(ActionType.SCROLL, target=missing_loc), scr)

    assert explicit.ok is True
    assert explicit.achieved["points"] == [10, 20, 300, 400]
    assert scoped.ok is True
    assert scoped.achieved["points"] == [200, 560, 200, 240]
    assert missing.ok is False
    assert missing.error_code == ELEMENT_NOT_FOUND


def test_input_back_resets_return_flag_clamps_count_and_checks_target_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Aradaki başka aksiyon Return bayrağını sıfırlar; hedef dışında geri düğmesine basılmaz."""
    client, _ = _install_wda_server(monkeypatch, handler=lambda m, p, b: _json_bytes({"value": None}))
    client.session = "S1"
    host = FakeHost(client, size=(400, 800))
    host.keyboard = True
    host.back_button = Bounds(x1=16, y1=66, x2=60, y2=110)
    performer = InputPerformer(host)
    inside = _screen([], is_target_app=True)
    outside = _screen([], is_target_app=False)

    first = performer.perform(_action(ActionType.BACK), inside)
    performer.perform(_action(ActionType.WAIT, params={"ms": 10}), inside)
    second = performer.perform(_action(ActionType.BACK), inside)
    multi = performer.perform(_action(ActionType.BACK, params={"count": 50}), inside)
    off_app = performer.perform(_action(ActionType.BACK, params={"count": 2}), outside)

    assert first.achieved == {"method": "return_key", "count": 1}
    assert second.achieved == {"method": "return_key", "count": 1}
    assert multi.achieved == {"method": "back_button", "count": 20}
    assert off_app.achieved == {"method": "edge_swipe", "count": 2}


def test_input_rotate_toggles_and_honors_explicit_orientation(monkeypatch: pytest.MonkeyPatch) -> None:
    """`ROTATE` yön verilmezse boyuta göre çevirir, verilince istenen yöne gider."""
    client, server = _install_wda_server(monkeypatch, handler=lambda m, p, b: _json_bytes({"value": None}))
    client.session = "S1"
    host = FakeHost(client, size=(400, 800))
    performer = InputPerformer(host)
    scr = _screen([])

    r1 = performer.perform(_action(ActionType.ROTATE), scr)
    host.size = (800, 400)
    r2 = performer.perform(_action(ActionType.ROTATE), scr)
    r3 = performer.perform(_action(ActionType.ROTATE, params={"orientation": "right"}), scr)
    r4 = performer.perform(_action(ActionType.ROTATE, params={"orientation": "portrait"}), scr)

    assert [r.achieved["orientation"] for r in (r1, r2, r3, r4)] == [
        "landscape",
        "portrait",
        "landscape",
        "portrait",
    ]
    posted = [call.body["orientation"] for call in server.calls if call.body is not None]
    assert posted == ["LANDSCAPE", "PORTRAIT", "LANDSCAPE", "PORTRAIT"]


def test_input_deep_link_padding_validation_and_host_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deep link boş/geçersiz URI ve konak hatasında `ACTION_FAILED`, geçerli dolguda adres üretir."""
    client, _ = _install_wda_server(monkeypatch)
    host = FakeHost(client)
    performer = InputPerformer(host)
    scr = _screen([])

    empty = performer.perform(_action(ActionType.OPEN_DEEP_LINK), scr)
    nul = performer.perform(_action(ActionType.OPEN_DEEP_LINK, payload="aegis://a\x00b"), scr)
    too_long = performer.perform(
        _action(ActionType.OPEN_DEEP_LINK, payload="aegis://x", params={"pad": 25_000}), scr
    )
    valid = performer.perform(
        _action(ActionType.OPEN_DEEP_LINK, payload="aegis://not", params={"pad": 4}), scr
    )
    host.open_url_error = DriverError("şema kayıtlı değil")
    host_err = performer.perform(_action(ActionType.OPEN_DEEP_LINK, payload="aegis://yok"), scr)

    assert empty.ok is False
    assert empty.error_code == ACTION_FAILED
    assert nul.ok is False
    assert nul.error_code == ACTION_FAILED
    assert too_long.ok is False
    assert too_long.error_code == ACTION_FAILED
    assert valid.ok is True
    assert host.opened_urls[0] == "aegis://notAAAA"
    assert host_err.ok is False
    assert host_err.error_code == ACTION_FAILED


def test_input_launch_reset_and_wait_delegate_and_contain_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """`WAIT`, `LAUNCH` ve `RESET` konağa devredilir; konak hataları `ACTION_FAILED` olur."""
    client, _ = _install_wda_server(monkeypatch)
    host = FakeHost(client)
    performer = InputPerformer(host)
    scr = _screen([])

    wait_res = performer.perform(_action(ActionType.WAIT, params={"ms": 250}), scr)
    assert wait_res.ok is True
    assert wait_res.ended_at - wait_res.started_at == pytest.approx(0.25)

    assert performer.perform(_action(ActionType.LAUNCH), scr).ok is True
    assert performer.perform(_action(ActionType.RESET, params={"level": "clear_data"}), scr).ok is True
    assert host.launched == 1
    assert host.resets == [ResetLevel.CLEAR_DATA]

    host.launch_error = DriverTimeout("başlatma zaman aşımı")
    host.reset_error = DriverError("snapshot desteklenmiyor")
    launch_fail = performer.perform(_action(ActionType.LAUNCH), scr)
    reset_fail = performer.perform(_action(ActionType.RESET, params={"level": "snapshot"}), scr)
    assert launch_fail.ok is False
    assert launch_fail.error_code == ACTION_FAILED
    assert reset_fail.ok is False
    assert reset_fail.error_code == ACTION_FAILED
