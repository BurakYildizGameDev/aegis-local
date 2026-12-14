"""A15 kabul ölçütleri, cihazsız: gerçek proxy + gerçek AegisTarget backend'i (ADR 0008).

- T17 canary ile kesin bulunur, T18 bulunur; korunan uç noktalar temiz çıkar,
- `--dry-run` hiçbir istek göndermez, kapsam dışına istek gitmez, hız sınırına uyulur.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest

pytest.importorskip("mitmproxy")
pytest.importorskip("fastapi")

import httpx
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.authz import build_tester, checked_scope
from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig
from aegis.network.proxy_manager import ProxyManager
from aegis.oracles.network.authz import candidate_for

from .test_proxy_capture import CANARY, EMAIL, PASSWORD, backend, ca_dir, client, start

__all__ = ["backend", "ca_dir", "start"]  # pytest fixture'ları

SECOND = {"email": "demo2@aegis.test", "password": "Aegis-2027"}


def scope_file(
    tmp_path: Path, hosts: list[str], sessions: dict[str, str] | None = None, rps: float = 50
) -> Path:
    path = tmp_path / "scope.yaml"
    data = {
        "authorization": {"statement": "Sahibiyim", "owner": "Test", "date": "2026-12-14"},
        "network": {"allowed_hosts": hosts, "active_tests": {"authz": True, "rate_limit_rps": rps}},
        "sessions": {u: {"headers": {"Authorization": f"Bearer {t}"}} for u, t in (sessions or {}).items()},
    }
    path.write_text(json.dumps(data), encoding="utf-8")  # JSON geçerli YAML'dır
    return path


def login(http: httpx.Client, email: str = EMAIL, password: str = PASSWORD) -> str:
    return str(http.post("/login", json={"email": email, "password": password}).json()["access_token"])


def wander(http: httpx.Client) -> str:
    """Uygulamanın yaptığı gibi: giriş, not ekleme, notu geri okuma, yönetici ekranı."""
    token = login(http)
    http.headers["Authorization"] = f"Bearer {token}"
    note = http.post("/notes", json={"title": CANARY, "body": "x"}).json()["id"]
    for path in (f"/notes/{note}", "/notes/1", "/notes", "/admin/stats"):
        assert http.get(path).status_code == 200
    return token


def test_t17_and_t18_from_captured_sessions(
    start: Callable[..., ProxyManager], backend: str, tmp_path: Path
) -> None:
    host = backend.removeprefix("http://")
    manager = start(epoch=time.time())
    scope = checked_scope(scope_file(tmp_path, [host]))
    tester = build_tester(
        RunConfig(), scope, SystemClock(), manager.flows_path, tmp_path / "out", sessions=manager.sessions
    )

    def drain(count: int) -> None:
        deadline = time.monotonic() + 15
        seen = 0
        while seen < count:
            seen += len(manager.drain()[0])
            assert time.monotonic() < deadline
            time.sleep(0.02)

    with client(manager, backend) as http:
        token_a = wander(http)
        drain(6)
        tester.freeze_user_a()
        assert not tester.user_b_ready()
        tester.start_user_b()
        del http.headers["Authorization"]
        token_b = login(http, **SECOND)
        http.headers["Authorization"] = f"Bearer {token_b}"
        http.get("/notes")
        drain(2)
    assert tester.user_b_ready()
    outcome = tester.run()
    results = {c.path_template: c for c in outcome.checks}
    candidates = {p: candidate_for(c, 1) for p, c in results.items()}
    assert {p: (c.rule_id, c.confidence.value) for p, c in candidates.items() if c} == {
        "/notes/{id}": ("AUTHZ-IDOR-001", "confirmed"),  # T17
        "/admin/stats": ("AUTHZ-NOAUTH-001", "likely"),  # T18
    }
    assert results["/notes"].verdict.value == "protected"  # negatif kontrol
    assert CANARY in results["/notes/{id}"].answers["user_b"].excerpt  # type: ignore[index, operator]
    text = (tmp_path / "out/authz_flows.jsonl").read_text(encoding="utf-8")
    assert token_a not in text
    assert token_b not in text


# ---------------------------------------------------------------- `aegis authz`
class Counter(BaseHTTPRequestHandler):
    stamps: list[float] = []  # noqa: RUF012

    def do_GET(self) -> None:
        self.stamps.append(time.monotonic())
        body = json.dumps({"title": "sade", "path": self.path}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture
def counter() -> Iterator[str]:
    Counter.stamps = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Counter)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def recorded_run(tmp_path: Path, host: str, count: int = 5) -> Path:
    name, port = host.split(":")
    rows = [
        {
            "flow_id": f"N{n:06d}",
            "ts_request": n,
            "scheme": "http",
            "host": name,
            "port": int(port),
            "method": "GET",
            "path": f"/r{n}/7",
            "path_template": f"/r{n}/{{id}}",
            "status": 200,
            "credentials": [{"part": "request_header", "name": "authorization"}],
        }
        for n in range(count)
    ]
    directory = tmp_path / "run/network"
    directory.mkdir(parents=True)
    (directory / "flows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return tmp_path / "run"


def invoke(tmp_path: Path, scope: Path, run: Path, *extra: str) -> Any:
    args = ["authz", "--run", str(run), "--scope", str(scope), "--out", str(tmp_path / "out"), *extra]
    return CliRunner().invoke(app, args)


def test_dry_run_sends_no_request(counter: str, tmp_path: Path) -> None:
    run = recorded_run(tmp_path, counter)
    result = invoke(tmp_path, scope_file(tmp_path, [counter]), run, "--dry-run")
    assert result.exit_code == 0, result.output
    assert "plan: 5 uç nokta, en çok 15 istek" in result.output
    assert "/r3/7" in result.output
    assert Counter.stamps == []
    assert not (tmp_path / "out").exists()


def test_out_of_scope_host_gets_no_request(counter: str, tmp_path: Path) -> None:
    run = recorded_run(tmp_path, counter)
    scope = scope_file(tmp_path, ["api.example.com"], {"user_a": "token-a-1234567890"})
    result = invoke(tmp_path, scope, run)
    assert result.exit_code == 0, result.output
    assert Counter.stamps == []
    report = json.loads(next((tmp_path / "out").rglob("report.json")).read_text(encoding="utf-8"))
    assert any("5 uç noktaya istek gönderilmedi" in note for note in report["limitations"])


def test_rate_limit_is_respected(counter: str, tmp_path: Path) -> None:
    run = recorded_run(tmp_path, counter)
    tokens = {"user_a": "token-a-1234567890", "user_b": "token-b-1234567890"}
    result = invoke(tmp_path, scope_file(tmp_path, [counter], tokens, rps=10), run, "--fail-on", "none")
    assert result.exit_code == 0, result.output
    stamps = Counter.stamps
    assert len(stamps) >= 10
    measured = (len(stamps) - 1) / (stamps[-1] - stamps[0])
    assert measured <= 10 * 1.1  # kabul ölçütü


def test_command_reports_and_explains(
    start: Callable[..., ProxyManager], backend: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bitmiş koşunun kaydı + kapsam dosyasındaki token'lar."""
    manager = start(epoch=time.time())
    with client(manager, backend) as http:
        monkeypatch.setenv("T_A", wander(http))
        monkeypatch.setenv("T_B", login(http, **SECOND))
    manager.stop()
    scope = scope_file(
        tmp_path, [backend.removeprefix("http://")], {"user_a": "${env:T_A}", "user_b": "${env:T_B}"}
    )
    result = invoke(tmp_path, scope, manager.network_dir.parent)
    assert result.exit_code == 1, result.output  # kritik bulgu
    assert "AUTHZ-IDOR-001" in result.output
    run = next((tmp_path / "out").iterdir())
    report = json.loads((run / "report.json").read_text(encoding="utf-8"))
    assert {f["rule_id"] for f in report["findings"]} == {"AUTHZ-IDOR-001", "AUTHZ-NOAUTH-001"}
    assert all(f["evidence"] for f in report["findings"])
    assert report["run"]["mode"] == "authz"
    assert "<h2>Yetkilendirme</h2>" in (run / "report.html").read_text(encoding="utf-8")
    for path in run.rglob("*"):
        if path.is_file():
            assert os.environ["T_A"] not in path.read_text(encoding="utf-8", errors="replace"), path


def test_command_needs_the_owner_session(counter: str, tmp_path: Path) -> None:
    result = invoke(tmp_path, scope_file(tmp_path, [counter]), recorded_run(tmp_path, counter))
    assert result.exit_code == 3
    assert "sessions.user_a" in result.output
    assert Counter.stamps == []
