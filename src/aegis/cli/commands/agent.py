"""`aegis agent serve` — sürücüyü RPC ile başka bir makineye açan ajan (ADR 0040)."""

from __future__ import annotations

import contextlib
import os
import secrets
import shutil
import tempfile
from pathlib import Path
from typing import Annotated

import typer

from aegis.core.errors import ExitCode
from aegis.core.models import Platform
from aegis.drivers.android.agent import AndroidDriverFactory
from aegis.drivers.fake.app_model import load_app_model
from aegis.drivers.fake.driver import FakeDriver
from aegis.drivers.rpc.protocol import TOKEN_MIN_LENGTH
from aegis.drivers.rpc.server import AgentClock, RpcDriverServer

app = typer.Typer(no_args_is_help=True, help="Uzak sürücü ajanı.")
LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
TOKEN_HELP = "Token dosyası; yoksa üretilir. İstemciye güvenli yoldan taşıyın."
MODEL_HELP = "fake sürücü için uygulama YAML dosyası."
PORT_FILE_HELP = "Seçilen port buraya yazılır."
SHARE_HELP = "İstemciyle paylaşılan klasör (dosyalar kopyalanmaz)."
REMOTE_HELP = "Yerel olmayan adreste dinle (TLS yok: güvenilir ağ ya da SSH tüneli)."


def _token(path: Path) -> str:
    """Dosya varsa token oradan okunur; yoksa rastgele üretilir ve yalnızca sahibinin okuyabileceği
    dosyaya yazılır."""
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    path.write_text(token, encoding="utf-8")
    with contextlib.suppress(OSError):  # Windows'ta POSIX izinleri yok
        os.chmod(path, 0o600)
    return token


@app.command("serve")
def serve(
    token_file: Annotated[Path, typer.Option("--token-file", help=TOKEN_HELP)],
    model: Annotated[Path | None, typer.Option("--model", help=MODEL_HELP)] = None,
    driver: Annotated[str, typer.Option("--driver", help="Sürücü türü: fake veya android.")] = "fake",
    work_dir_option: Annotated[
        Path | None, typer.Option("--work-dir", help="Ajanın kalıcı çalışma dizini.")
    ] = None,
    host: Annotated[str, typer.Option("--host", help="Dinlenecek adres.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="0: boş bir port seçilir.")] = 0,
    port_file: Annotated[Path | None, typer.Option("--port-file", help=PORT_FILE_HELP)] = None,
    share_dir: Annotated[Path | None, typer.Option("--share-dir", help=SHARE_HELP)] = None,
    allow_remote: Annotated[bool, typer.Option("--allow-remote", help=REMOTE_HELP)] = False,
) -> None:
    """Sürücüyü RPC ile açar; tek istemciye hizmet eder, Ctrl+C ile kapanır."""
    if driver not in {"fake", "android"}:
        typer.echo(f"'{driver}' sürücüsü ajan olarak desteklenmiyor", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_ERROR))
    if driver == "fake" and model is None:
        typer.echo("fake sürücü için --model gerekli", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_ERROR))
    if driver == "android" and model is not None:
        typer.echo("android sürücüsü --model kullanmaz", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_ERROR))
    if host not in LOCAL_HOSTS and not allow_remote:
        typer.echo("yerel olmayan adres için --allow-remote gerekli", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_ERROR))
    token = _token(token_file)
    if len(token) < TOKEN_MIN_LENGTH:
        typer.echo(f"token en az {TOKEN_MIN_LENGTH} karakter olmalı: {token_file}", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_ERROR))
    temporary_work_dir = work_dir_option is None
    work_dir = work_dir_option or Path(tempfile.mkdtemp(prefix="aegis-agent-"))
    work_dir.mkdir(parents=True, exist_ok=True)
    clock = AgentClock()
    factory = AndroidDriverFactory(work_dir, clock) if driver == "android" else None
    active_driver: FakeDriver | None = None
    if driver == "fake":
        assert model is not None
        active_driver = FakeDriver(load_app_model(model), clock)
    server = RpcDriverServer(
        active_driver,
        token,
        host,
        port,
        share_dir,
        work_dir,
        clock=clock,
        driver_factory=factory,
        platform=Platform.ANDROID if factory else None,
    )
    try:
        actual_port = server.start()
        if port_file:
            port_file.parent.mkdir(parents=True, exist_ok=True)
            port_file.write_text(str(actual_port), encoding="ascii")
        typer.echo(f"RPC ajanı {host}:{actual_port} üzerinde hazır (token: {token_file})")
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()
    finally:
        server.shutdown()
        if factory is not None:
            factory.close()
        if temporary_work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)
