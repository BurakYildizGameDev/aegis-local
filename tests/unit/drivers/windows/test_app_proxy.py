"""(W13, ADR 0050) Proxy yalnız başlatılan uygulamanın ortamına ve komut satırına yazılır."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.models import Capability, NetworkMode, NetworkSpec
from aegis.drivers.windows import app_proxy, jab
from aegis.drivers.windows.driver import WindowsDriver
from aegis.drivers.windows.process import LaunchPlan, build_launch_env

NETWORK = NetworkSpec(mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=8099, app_only=True)


class FakeProc:
    def __init__(self) -> None:
        self.launches: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def launch(self, args: Sequence[str] = (), env: dict[str, str] | None = None) -> int:
        self.launches.append((tuple(args), dict(env or {})))
        return 7


def _driver(tmp_path: Path, plan: LaunchPlan) -> tuple[WindowsDriver, Any]:
    drv = WindowsDriver(RunConfig(), FakeClock(), tmp_path / "run", allow_unisolated=True)
    drv.plan = plan
    drv._network = NETWORK
    return drv, FakeProc()


def _plan(exe: Path) -> LaunchPlan:
    return LaunchPlan("installed", exe, None, exe, None, exe.stem, None)


def test_proxy_reaches_the_app_until_it_is_released(tmp_path: Path) -> None:
    drv, proc = _driver(tmp_path, _plan(tmp_path / "demo.exe"))
    assert Capability.NETWORK_PROXY in drv.capabilities()
    drv._extra_env = {app_proxy.WEBVIEW2_ARGS_ENV: "--x"}
    drv._java_env = {jab.JAVA_TOOL_OPTIONS: "-Dy"}
    drv._launch_proc(proc, ("dosya.txt",))
    args, env = proc.launches[0]
    assert args == ("dosya.txt",)  # Chromium olmayan uygulamaya bilmediği argüman verilmez
    assert env["HTTP_PROXY"] == env["HTTPS_PROXY"] == "http://127.0.0.1:8099"
    assert env[app_proxy.WEBVIEW2_ARGS_ENV].startswith("--proxy-server=127.0.0.1:8099 ")
    assert env[app_proxy.WEBVIEW2_ARGS_ENV].endswith(" --x")
    assert env[jab.JAVA_TOOL_OPTIONS].endswith("-Dhttp.nonProxyHosts= -Dy")
    drv.release_network()
    drv._extra_env = drv._java_env = {}
    drv._launch_proc(proc, ())
    assert proc.launches[1] == ((), {})


def test_electron_gets_chromium_arguments_and_node_ca(tmp_path: Path) -> None:
    (tmp_path / "chrome_100_percent.pak").touch()
    ca = tmp_path / "ca.pem"
    args, env = app_proxy.proxy_launch(
        NETWORK.model_copy(update={"ca_cert_path": ca}), tmp_path / "electron.exe"
    )
    assert args == ("--proxy-server=127.0.0.1:8099", "--proxy-bypass-list=<-loopback>")
    assert env["NODE_EXTRA_CA_CERTS"] == str(ca)


def test_packaged_app_runs_without_the_proxy(tmp_path: Path) -> None:
    drv, proc = _driver(tmp_path, LaunchPlan("aumid", tmp_path, None, None, "F!App", "demo", "F"))
    assert Capability.NETWORK_PROXY not in drv.capabilities()
    drv._launch_proc(proc, ())
    drv._launch_proc(proc, ())
    assert proc.launches == [((), {}), ((), {})]
    assert [n["name"] for n in drv.drain_notices()] == ["network_not_applied"]


def test_inherited_proxy_settings_are_replaced() -> None:
    base = {"http_proxy": "http://sirket:1", "NO_PROXY": "localhost", "Path": "p"}
    merged = build_launch_env({"HTTP_PROXY": "http://127.0.0.1:8099", "NO_PROXY": ""}, base)
    assert merged == {"HTTP_PROXY": "http://127.0.0.1:8099", "Path": "p"}
