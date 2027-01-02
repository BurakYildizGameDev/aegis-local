"""`aegis agent` ve `aegis payloads` CLI komutlarının birim testleri."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import pytest
from click import unstyle
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.commands import agent, payloads
from aegis.core.errors import ExitCode
from aegis.core.models import Platform
from aegis.drivers.android.agent import AndroidDriverFactory
from aegis.drivers.fake.driver import FakeDriver
from aegis.drivers.windows.agent import WindowsDriverFactory

RUNNER = CliRunner()
HELP_ENV: dict[str, str] = {"NO_COLOR": "1", "COLUMNS": "120"}

MINIMAL_FAKE_MODEL = """\
app_id: com.aegis.test.mini
version_name: "1.0"
start: home
screens:
  home:
    window: .HomeActivity
    elements:
      - {id: open_detail, type: button, text: "Detay", goto: detail}
  detail:
    window: .DetailActivity
    elements:
      - {id: info, type: text, text: "Merhaba"}
"""


class _StubServer:
    """Gerçek soket açmadan `RpcDriverServer` davranışını taklit eden sunucu."""

    def __init__(
        self,
        driver: Any,
        token: str,
        host: str,
        port: int,
        share_dir: Path | None,
        work_dir: Path,
        *,
        clock: Any = None,
        driver_factory: Any = None,
        platform: Platform | None = None,
        bound_port: int = 45123,
        serve_exc: BaseException | None = None,
    ) -> None:
        """Sunucuya iletilen yapılandırmayı saklar."""
        self.driver = driver
        self.token = token
        self.host = host
        self.port = port
        self.share_dir = share_dir
        self.work_dir = work_dir
        self.clock = clock
        self.driver_factory = driver_factory
        self.platform = platform
        self._bound_port = bound_port
        self._serve_exc = serve_exc
        self.started = False
        self.served = False
        self.shut_down = False

    def start(self) -> int:
        """Gerçek dinleme yapmadan seçilen portu döndürür."""
        self.started = True
        return self.port if self.port > 0 else self._bound_port

    def serve_forever(self) -> None:
        """Sonsuza dek beklemeden hemen döner veya yapılandırılan istisnayı fırlatır."""
        self.served = True
        if self._serve_exc is not None:
            raise self._serve_exc

    def shutdown(self) -> None:
        """Kapanış çağrısını kaydeder."""
        self.shut_down = True


def _install_stub_server(
    monkeypatch: pytest.MonkeyPatch,
    *,
    bound_port: int = 45123,
    serve_exc: BaseException | None = None,
) -> list[_StubServer]:
    """`agent.RpcDriverServer` sınıfını soket açmayan sahte sunucuyla değiştirir."""
    created: list[_StubServer] = []

    def _factory(
        driver: Any,
        token: str,
        host: str,
        port: int,
        share_dir: Path | None,
        work_dir: Path,
        *,
        clock: Any = None,
        driver_factory: Any = None,
        platform: Platform | None = None,
    ) -> _StubServer:
        server = _StubServer(
            driver,
            token,
            host,
            port,
            share_dir,
            work_dir,
            clock=clock,
            driver_factory=driver_factory,
            platform=platform,
            bound_port=bound_port,
            serve_exc=serve_exc,
        )
        created.append(server)
        return server

    monkeypatch.setattr(agent, "RpcDriverServer", _factory)
    return created


def _patch_mkdtemp(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Geçici çalışma dizinlerinin yalnızca `tmp_path` altında açılmasını sağlar."""
    root = tmp_path / "mkdtemp_root"
    root.mkdir(parents=True, exist_ok=True)
    counter = 0

    def _fake_mkdtemp(prefix: str = "tmp") -> str:
        nonlocal counter
        counter += 1
        target = root / f"{prefix}{counter}"
        target.mkdir()
        return str(target)

    monkeypatch.setattr(agent.tempfile, "mkdtemp", _fake_mkdtemp)
    return root


def _write_model(tmp_path: Path, name: str = "mini.yaml") -> Path:
    """Test için geçerli en küçük sahte uygulama modelini yazar."""
    path = tmp_path / name
    path.write_text(MINIMAL_FAKE_MODEL, encoding="utf-8")
    return path


# ---------------------------------------------------------------- aegis agent


def test_agent_help_lists_serve_command() -> None:
    """`aegis agent --help` ve argümansız çağrı yardım metnini ve `serve` alt komutunu gösterir."""
    help_result = RUNNER.invoke(app, ["agent", "--help"], env=HELP_ENV)
    assert help_result.exit_code == 0
    assert "Uzak sürücü ajanı" in help_result.output
    assert "serve" in help_result.output

    no_args_result = RUNNER.invoke(app, ["agent"], env=HELP_ENV)
    assert no_args_result.exit_code in (0, 2)
    assert "serve" in no_args_result.output


def test_agent_serve_requires_token_file() -> None:
    """`--token-file` verilmediğinde kullanım hatasıyla (çıkış kodu 2) reddedilir."""
    result = RUNNER.invoke(app, ["agent", "serve"], env=HELP_ENV)
    assert result.exit_code == 2
    assert "token-file" in unstyle(result.output)  # GitHub Actions çıktıyı renklendirir


@pytest.mark.parametrize(
    ("extra_args", "expected_message"),
    [
        (["--driver", "ios"], "'ios' sürücüsü ajan olarak desteklenmiyor"),
        (["--driver", "fake"], "fake sürücü için --model gerekli"),
        (["--driver", "android", "--model", "{model}"], "android sürücüsü --model kullanmaz"),
        (["--driver", "windows"], "Windows sürücüsü için --allow-unisolated gerekli"),
        (
            ["--driver", "windows", "--allow-install"],
            "Windows sürücüsü için --allow-unisolated gerekli",
        ),
        (
            ["--driver", "windows", "--allow-unisolated", "--model", "{model}"],
            "windows sürücüsü --model kullanmaz",
        ),
        (
            ["--driver", "fake", "--model", "{model}", "--allow-unisolated"],
            "yalnızca --driver windows ile kullanılabilir",
        ),
        (
            ["--driver", "fake", "--model", "{model}", "--allow-install"],
            "yalnızca --driver windows ile kullanılabilir",
        ),
        (
            ["--driver", "android", "--allow-unisolated"],
            "yalnızca --driver windows ile kullanılabilir",
        ),
        (
            ["--driver", "android", "--allow-install"],
            "yalnızca --driver windows ile kullanılabilir",
        ),
        (
            ["--driver", "fake", "--model", "{model}", "--host", "0.0.0.0"],
            "yerel olmayan adres için --allow-remote gerekli",
        ),
        (
            ["--driver", "fake", "--model", "{model}", "--host", "192.168.1.50"],
            "yerel olmayan adres için --allow-remote gerekli",
        ),
    ],
)
def test_agent_serve_rejects_invalid_option_combinations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra_args: list[str],
    expected_message: str,
) -> None:
    """Geçersiz sürücü/seçenek birleşimleri CONFIG_ERROR (3) verir ve token dosyası üretmez."""
    servers = _install_stub_server(monkeypatch)
    model_path = _write_model(tmp_path)
    token_file = tmp_path / "missing.token"
    resolved_args = [arg.format(model=model_path) for arg in extra_args]

    result = RUNNER.invoke(
        app,
        ["agent", "serve", "--token-file", str(token_file), *resolved_args],
    )

    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert expected_message in result.output
    assert not token_file.exists()
    assert servers == []


@pytest.mark.parametrize(
    "raw_token",
    [
        "",
        "   \n\t  ",
        "kisa-gizli-token-12345",
        "x" * 31,
        "  " + "z" * 31 + "\n",
    ],
)
def test_agent_serve_rejects_short_token_without_leaking_value(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    raw_token: str,
) -> None:
    """32 karakterden kısa token CONFIG_ERROR (3) ile reddedilir ve token çıktıda görünmez."""
    servers = _install_stub_server(monkeypatch)
    model_path = _write_model(tmp_path)
    token_file = tmp_path / "short.token"
    token_file.write_text(raw_token, encoding="utf-8")

    result = RUNNER.invoke(
        app,
        [
            "agent",
            "serve",
            "--token-file",
            str(token_file),
            "--driver",
            "fake",
            "--model",
            str(model_path),
        ],
    )

    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert "32" in result.output
    assert str(token_file) in result.output
    stripped = raw_token.strip()
    if stripped:
        assert stripped not in result.output
    assert servers == []


def test_agent_serve_generates_token_hides_it_and_writes_port_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Yoksa token üretir, çıktıda gizler, port dosyasını atomik yazar ve Ctrl+C ile temiz çıkar."""
    servers = _install_stub_server(monkeypatch, bound_port=47890, serve_exc=KeyboardInterrupt())
    model_path = _write_model(tmp_path)
    token_file = tmp_path / "nested" / "agent.token"
    port_file = tmp_path / "ports" / "agent.port"
    share_dir = tmp_path / "share"
    share_dir.mkdir()
    work_dir = tmp_path / "work"

    result = RUNNER.invoke(
        app,
        [
            "agent",
            "serve",
            "--token-file",
            str(token_file),
            "--driver",
            "fake",
            "--model",
            str(model_path),
            "--port",
            "0",
            "--port-file",
            str(port_file),
            "--share-dir",
            str(share_dir),
            "--work-dir",
            str(work_dir),
        ],
    )

    assert result.exit_code == 0
    assert token_file.is_file()
    generated_token = token_file.read_text(encoding="utf-8").strip()
    assert len(generated_token) >= 32
    if os.name != "nt":
        assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert generated_token not in result.output
    assert f"127.0.0.1:47890 üzerinde hazır (token: {token_file})" in result.output
    assert port_file.read_text(encoding="ascii") == "47890"
    assert not port_file.with_name(port_file.name + ".tmp").exists()
    assert work_dir.is_dir()
    assert len(servers) == 1
    server = servers[0]
    assert isinstance(server.driver, FakeDriver)
    assert server.token == generated_token
    assert server.share_dir == share_dir
    assert server.started
    assert server.served
    assert server.shut_down


def test_agent_serve_uses_existing_token_trimmed_and_never_prints_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Var olan 32 karakterlik token dosyasındaki boşluklar kırpılır, dosya bozulmaz ve token sızmaz."""
    servers = _install_stub_server(monkeypatch, bound_port=48100)
    model_path = _write_model(tmp_path)
    secret_token = "S3cr3tTokenBoundaryValue12345678"
    assert len(secret_token) == 32
    raw_content = f"  {secret_token}\n"
    token_file = tmp_path / "existing.token"
    token_file.write_text(raw_content, encoding="utf-8")
    work_dir = tmp_path / "work"

    result = RUNNER.invoke(
        app,
        [
            "agent",
            "serve",
            "--token-file",
            str(token_file),
            "--driver",
            "fake",
            "--model",
            str(model_path),
            "--port",
            "7700",
            "--work-dir",
            str(work_dir),
        ],
    )

    assert result.exit_code == 0
    assert token_file.read_text(encoding="utf-8") == raw_content
    assert "127.0.0.1:7700" in result.output
    assert secret_token not in result.output
    assert len(servers) == 1
    assert servers[0].token == secret_token


@pytest.mark.parametrize(
    ("host", "allow_remote"),
    [
        ("127.0.0.1", False),
        ("::1", False),
        ("localhost", False),
        ("0.0.0.0", True),
        ("10.0.0.5", True),
    ],
)
def test_agent_serve_accepts_local_hosts_and_explicit_allow_remote(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    allow_remote: bool,
) -> None:
    """Yerel adresler doğrudan, uzak adresler `--allow-remote` ile kabul edilir."""
    servers = _install_stub_server(monkeypatch, bound_port=46001)
    model_path = _write_model(tmp_path)
    token_file = tmp_path / "host.token"
    secret_token = "HostTestSecretTokenValue1234567890"
    token_file.write_text(secret_token, encoding="utf-8")
    args = [
        "agent",
        "serve",
        "--token-file",
        str(token_file),
        "--driver",
        "fake",
        "--model",
        str(model_path),
        "--host",
        host,
        "--work-dir",
        str(tmp_path / "work"),
    ]
    if allow_remote:
        args.append("--allow-remote")

    result = RUNNER.invoke(app, args)

    assert result.exit_code == 0
    assert f"{host}:46001" in result.output
    assert secret_token not in result.output
    assert len(servers) == 1
    assert servers[0].host == host


def test_agent_serve_removes_temporary_work_dir_after_shutdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--work-dir` verilmediğinde açılan geçici çalışma dizini kapanışta silinir."""
    servers = _install_stub_server(monkeypatch)
    temp_root = _patch_mkdtemp(monkeypatch, tmp_path)
    model_path = _write_model(tmp_path)
    token_file = tmp_path / "temp_work.token"
    secret_token = "TempWorkDirSecretTokenValue1234567"
    token_file.write_text(secret_token, encoding="utf-8")

    result = RUNNER.invoke(
        app,
        [
            "agent",
            "serve",
            "--token-file",
            str(token_file),
            "--driver",
            "fake",
            "--model",
            str(model_path),
        ],
    )

    assert result.exit_code == 0
    assert secret_token not in result.output
    assert len(servers) == 1
    assert servers[0].work_dir.parent == temp_root
    assert not servers[0].work_dir.exists()


def test_agent_serve_android_driver_wires_factory_and_closes_on_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--driver android` fabrikayı bağlar, kapanışta kapatır ve token sızdırmaz."""
    servers = _install_stub_server(monkeypatch, bound_port=47001)
    closed: list[bool] = []

    def _record_close(_self: AndroidDriverFactory) -> None:
        closed.append(True)

    monkeypatch.setattr(AndroidDriverFactory, "close", _record_close)
    token_file = tmp_path / "android.token"
    secret_token = "AndroidDriverSecretTokenValue12345"
    token_file.write_text(secret_token, encoding="utf-8")

    result = RUNNER.invoke(
        app,
        [
            "agent",
            "serve",
            "--token-file",
            str(token_file),
            "--driver",
            "android",
            "--work-dir",
            str(tmp_path / "android_work"),
        ],
    )

    assert result.exit_code == 0
    assert secret_token not in result.output
    assert len(servers) == 1
    server = servers[0]
    assert server.driver is None
    assert isinstance(server.driver_factory, AndroidDriverFactory)
    assert server.platform is Platform.ANDROID
    assert server.shut_down
    assert closed == [True]


def test_agent_serve_windows_driver_forwards_unisolated_and_install_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--driver windows` onay ve kurulum bayraklarını fabrikaya aktarır ve çıkışta kapatır."""
    servers = _install_stub_server(monkeypatch, bound_port=47002)
    closed: list[bool] = []

    def _record_close(_self: WindowsDriverFactory) -> None:
        closed.append(True)

    monkeypatch.setattr(WindowsDriverFactory, "close", _record_close)
    token_file = tmp_path / "windows.token"
    secret_token = "WindowsDriverSecretTokenValue12345"
    token_file.write_text(secret_token, encoding="utf-8")

    result = RUNNER.invoke(
        app,
        [
            "agent",
            "serve",
            "--token-file",
            str(token_file),
            "--driver",
            "windows",
            "--allow-unisolated",
            "--allow-install",
            "--work-dir",
            str(tmp_path / "win_work"),
        ],
    )

    assert result.exit_code == 0
    assert secret_token not in result.output
    assert len(servers) == 1
    server = servers[0]
    assert server.driver is None
    assert isinstance(server.driver_factory, WindowsDriverFactory)
    assert server.driver_factory.allow_unisolated is True
    assert server.driver_factory.allow_install is True
    assert server.platform is Platform.WINDOWS
    assert server.shut_down
    assert closed == [True]


def test_agent_serve_cleans_up_resources_when_server_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sunucu hata verse de kapanış, fabrika temizliği ve geçici dizin silme çalışır."""
    servers = _install_stub_server(monkeypatch, serve_exc=RuntimeError("soket koptu"))
    _patch_mkdtemp(monkeypatch, tmp_path)
    closed: list[bool] = []

    def _record_close(_self: AndroidDriverFactory) -> None:
        closed.append(True)

    monkeypatch.setattr(AndroidDriverFactory, "close", _record_close)
    token_file = tmp_path / "err.token"
    secret_token = "ErrorPathSecretTokenValue123456789"
    token_file.write_text(secret_token, encoding="utf-8")

    result = RUNNER.invoke(
        app,
        [
            "agent",
            "serve",
            "--token-file",
            str(token_file),
            "--driver",
            "android",
        ],
    )

    assert result.exit_code != 0
    assert isinstance(result.exception, RuntimeError)
    assert secret_token not in result.output
    assert len(servers) == 1
    assert servers[0].shut_down
    assert closed == [True]
    assert not servers[0].work_dir.exists()


@pytest.mark.parametrize("broken_content", [None, "app_id: [\n"])
def test_agent_serve_missing_or_invalid_model_returns_config_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    broken_content: str | None,
) -> None:
    """Eksik veya bozuk sahte model dosyası CONFIG_ERROR (3) ve hata iletisi döndürmelidir."""
    _install_stub_server(monkeypatch)
    token_file = tmp_path / "model_err.token"
    secret_token = "ModelErrorSecretTokenValue12345678"
    token_file.write_text(secret_token, encoding="utf-8")
    model_path = tmp_path / "broken_model.yaml"
    if broken_content is not None:
        model_path.write_text(broken_content, encoding="utf-8")

    result = RUNNER.invoke(
        app,
        [
            "agent",
            "serve",
            "--token-file",
            str(token_file),
            "--driver",
            "fake",
            "--model",
            str(model_path),
            "--work-dir",
            str(tmp_path / "work"),
        ],
    )

    assert result.exit_code == int(ExitCode.CONFIG_ERROR)
    assert result.output.strip() != ""
    assert secret_token not in result.output


# ---------------------------------------------------------------- aegis payloads


def test_payloads_help_shows_list_and_validate() -> None:
    """`aegis payloads --help` ve argümansız çağrı `list` ve `validate` alt komutlarını gösterir."""
    help_result = RUNNER.invoke(app, ["payloads", "--help"], env=HELP_ENV)
    assert help_result.exit_code == 0
    assert "list" in help_result.output
    assert "validate" in help_result.output

    no_args_result = RUNNER.invoke(app, ["payloads"], env=HELP_ENV)
    assert no_args_result.exit_code in (0, 2)
    assert "validate" in no_args_result.output


def test_payloads_validate_default_files_succeeds_with_extras() -> None:
    """Varsayılan `aegis payloads validate` hem payload kütüphanesini hem extra sözlüğünü doğrular."""
    result = RUNNER.invoke(app, ["payloads", "validate"])
    assert result.exit_code == 0
    lines = result.output.strip().splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("geçerli:")
    assert "payload," in lines[0]
    assert "UI'a gönderilmez" in lines[0]
    assert lines[1].startswith("geçerli: extra sözlüğü —")
    assert "anahtar," in lines[1]
    assert "mutasyon," in lines[1]
    assert "deep link mutasyonu" in lines[1]


def test_payloads_validate_custom_files_reports_exact_counts_without_extras(
    tmp_path: Path,
) -> None:
    """Özel `-f` dosyalarında sayılar doğru hesaplanır ve extra sözlüğü satırı yazılmaz."""
    file_a = tmp_path / "a.yaml"
    file_a.write_text(
        "version: 1\n"
        "payloads:\n"
        "  - id: demo.plain\n"
        "    category: boundary\n"
        "    value: 'abc'\n"
        "  - id: demo.blocked\n"
        "    category: encoding\n"
        '    value: "x\\u0000y"\n'
        "    ui_injectable: false\n",
        encoding="utf-8",
    )
    file_b = tmp_path / "b.yaml"
    file_b.write_text(
        "version: 1\n"
        "payloads:\n"
        "  - id: demo.chat\n"
        "    category: prompt_injection\n"
        "    generator: canary\n"
        "    params: {kind: free_text}\n"
        "    targets: [chat]\n",
        encoding="utf-8",
    )

    result = RUNNER.invoke(app, ["payloads", "validate", "-f", str(file_a), "-f", str(file_b)])

    assert result.exit_code == 0
    expected = (
        "geçerli: 3 payload, 3 kategori (boundary, encoding, prompt_injection); 1 tanesi UI'a gönderilmez"
    )
    assert result.output.strip() == expected
    assert "extra sözlüğü" not in result.output


@pytest.mark.parametrize(
    ("files_content", "expected_fragment"),
    [
        ([None], "bulunamadı"),
        (["version: 1\npayloads: [\n"], "YAML"),
        (
            [
                "version: 1\n"
                "payloads:\n"
                "  - id: bad.both\n"
                "    category: boundary\n"
                "    value: 'x'\n"
                "    generator: repeat\n"
                "    params: {char: 'A', count: 5}\n"
            ],
            "tam olarak biri",
        ),
        (
            ["version: 1\npayloads:\n  - id: gecersiz_kimlik\n    category: boundary\n    value: 'x'\n"],
            "geçersiz kimlik",
        ),
        (
            [
                "version: 1\npayloads:\n  - id: dup.one\n    category: boundary\n    value: 'a'\n",
                "version: 1\npayloads:\n  - id: dup.one\n    category: encoding\n    value: 'b'\n",
            ],
            "dup.one",
        ),
    ],
)
def test_payloads_validate_invalid_inputs_exit_2(
    tmp_path: Path,
    files_content: list[str | None],
    expected_fragment: str,
) -> None:
    """Eksik, bozuk, şemaya uymayan veya yinelenen kimlikli dosyalar çıkış kodu 2 verir."""
    args = ["payloads", "validate"]
    for idx, content in enumerate(files_content):
        path = tmp_path / f"p{idx}.yaml"
        if content is not None:
            path.write_text(content, encoding="utf-8")
        args.extend(["-f", str(path)])

    result = RUNNER.invoke(app, args)

    assert result.exit_code == 2
    assert result.output.startswith("geçersiz:")
    assert expected_fragment in result.output


def test_payloads_validate_default_fails_when_extra_dictionary_is_invalid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Varsayılan doğrulamada extra sözlüğü geçersizse çıkış kodu 2 ve hata iletisi döner."""
    bad_extras = tmp_path / "bad_extras.yaml"
    bad_extras.write_text("version: 1\nkeys: []\n", encoding="utf-8")
    real_resolve = payloads.resolve_payload_path

    def _patched_resolve(name: str) -> Path:
        if name.endswith("intent_extras.yaml"):
            return bad_extras
        return real_resolve(name)

    monkeypatch.setattr(payloads, "resolve_payload_path", _patched_resolve)

    result = RUNNER.invoke(app, ["payloads", "validate"])

    assert result.exit_code == 2
    assert result.output.startswith("geçersiz:")


def test_payloads_list_default_and_category_filter() -> None:
    """`aegis payloads list` varsayılan dosyaları birleştirir ve `--category` ile süzer."""
    all_result = RUNNER.invoke(app, ["payloads", "list"])
    assert all_result.exit_code == 0
    assert "len.empty" in all_result.output
    assert "pi.system_prompt" in all_result.output
    null_line = next(line for line in all_result.output.splitlines() if "ctrl.null_byte" in line)
    assert "[UI'a gönderilmez]" in null_line

    filtered = RUNNER.invoke(app, ["payloads", "list", "--category", "prompt_injection"])
    assert filtered.exit_code == 0
    filtered_lines = filtered.output.strip().splitlines()
    assert len(filtered_lines) > 0
    assert all("prompt_injection" in line for line in filtered_lines)
    assert "pi.system_prompt" in filtered.output
    assert "len.empty" not in filtered.output

    empty_filtered = RUNNER.invoke(app, ["payloads", "list", "-c", "olmayan_kategori"])
    assert empty_filtered.exit_code == 0
    assert empty_filtered.output == ""


def test_payloads_list_formats_truncation_escaping_canary_and_ui_flag(tmp_path: Path) -> None:
    """Listeleme uzunluğu, 40 karakter kırpmasını, kaçışları, canary ve UI işaretini doğru gösterir."""
    exact_40 = "A" * 40
    yaml_path = tmp_path / "formatted.yaml"
    yaml_path.write_text(
        "version: 1\n"
        "payloads:\n"
        "  - id: fmt.exact40\n"
        "    category: boundary\n"
        f"    value: '{exact_40}'\n"
        "  - id: fmt.over40\n"
        "    category: boundary\n"
        "    generator: repeat\n"
        "    params: {char: 'B', count: 45}\n"
        "  - id: fmt.nonprint\n"
        "    category: encoding\n"
        '    value: "ab\\u0000cd\\nef"\n'
        "    ui_injectable: false\n"
        "    targets: [free_text, chat]\n"
        "  - id: fmt.canary\n"
        "    category: canary\n"
        "    generator: canary\n"
        "    params: {kind: free_text}\n"
        "    targets: [email]\n"
        "  - id: fmt.tpl\n"
        "    category: canary\n"
        "    generator: template\n"
        "    params: {template: 'x-{canary}-y'}\n",
        encoding="utf-8",
    )

    result = RUNNER.invoke(app, ["payloads", "list", "--file", str(yaml_path)])

    assert result.exit_code == 0
    by_id = {line.split()[0]: line for line in result.output.strip().splitlines()}
    assert list(by_id) == ["fmt.exact40", "fmt.over40", "fmt.nonprint", "fmt.canary", "fmt.tpl"]

    assert "40 kr" in by_id["fmt.exact40"]
    assert exact_40 in by_id["fmt.exact40"]
    assert "…" not in by_id["fmt.exact40"]

    assert "45 kr" in by_id["fmt.over40"]
    assert "B" * 37 + "…" in by_id["fmt.over40"]
    assert "B" * 38 not in by_id["fmt.over40"]

    assert "free_text,chat" in by_id["fmt.nonprint"]
    assert "8 kr" in by_id["fmt.nonprint"]
    assert r"ab\x00cd\nef" in by_id["fmt.nonprint"]
    assert "[UI'a gönderilmez]" in by_id["fmt.nonprint"]

    assert "18 kr" in by_id["fmt.canary"]
    assert "AGC-000000-0001-00" in by_id["fmt.canary"]
    assert "[UI'a gönderilmez]" not in by_id["fmt.canary"]

    assert "22 kr" in by_id["fmt.tpl"]
    assert "x-AGC-000000-0001-00-y" in by_id["fmt.tpl"]


@pytest.mark.parametrize(
    ("files_content", "expected_fragment"),
    [
        ([None], "bulunamadı"),
        (["version: 1\npayloads: [\n"], "YAML"),
        (
            [
                "version: 1\npayloads:\n  - id: dup.item\n    category: boundary\n    value: '1'\n",
                "version: 1\npayloads:\n  - id: dup.item\n    category: boundary\n    value: '2'\n",
            ],
            "dup.item",
        ),
    ],
)
def test_payloads_list_invalid_or_missing_file_exits_2(
    tmp_path: Path,
    files_content: list[str | None],
    expected_fragment: str,
) -> None:
    """`aegis payloads list` eksik, bozuk veya yinelenen kimlikli dosyada çıkış kodu 2 verir."""
    args = ["payloads", "list"]
    for idx, content in enumerate(files_content):
        path = tmp_path / f"list_{idx}.yaml"
        if content is not None:
            path.write_text(content, encoding="utf-8")
        args.extend(["-f", str(path)])

    result = RUNNER.invoke(app, args)

    assert result.exit_code == 2
    assert result.output.startswith("hata:")
    assert expected_fragment in result.output


def test_payloads_validate_rejects_unknown_option() -> None:
    """`aegis payloads validate` tanımadığı `--category` seçeneğini çıkış kodu 2 ile reddeder."""
    result = RUNNER.invoke(app, ["payloads", "validate", "--category", "boundary"], env=HELP_ENV)
    assert result.exit_code == 2
