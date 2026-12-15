"""Typer kökü. Alt komutlar ilgili fazlarda eklenir (A2: run, A3: devices/doctor, ...)."""

import io
import sys
import traceback
from typing import Annotated

import typer

from aegis import __version__
from aegis.cli.commands import agent, cert, net, payloads, schema
from aegis.cli.commands.authz import authz
from aegis.cli.commands.devices import devices
from aegis.cli.commands.doctor import doctor
from aegis.cli.commands.replay import diff, minimize, replay
from aegis.cli.commands.report import report
from aegis.cli.commands.run import run
from aegis.cli.commands.static import static
from aegis.core.errors import ExitCode

app = typer.Typer(
    name="aegis",
    help="AegisLocal: yerel-öncelikli güvenlik, stres ve kaos testi orkestratörü.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(schema.app, name="schema")
app.add_typer(payloads.app, name="payloads")
app.add_typer(net.app, name="net")
app.add_typer(cert.app, name="cert")
app.add_typer(agent.app, name="agent")
app.command("run")(run)
app.command("devices")(devices)
app.command("doctor")(doctor)
app.command("report")(report)
app.command("replay")(replay)
app.command("minimize")(minimize)
app.command("diff")(diff)
app.command("static")(static)
app.command("authz")(authz)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"aegis {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def root(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            help="Sürümü yazdırıp çık.",
            callback=_version_callback,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """AegisLocal komutları."""


def main() -> None:
    """Konsol betiği giriş noktası (`aegis`)."""
    # Çıktı boruya/dosyaya yönlendirilince Windows yerel kod sayfasını kullanır (Türkçe: cp1254); "→" gibi
    # bir karakter komutu yarıda kesmesin, "?" olarak yazılsın.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    try:
        app()
    except Exception:
        # Python'un varsayılan çıkış kodu 1'dir; o kod "eşik üstü bulgu var" demek (TDD-1 §18.3).
        traceback.print_exc()
        sys.exit(int(ExitCode.TOOL_ERROR))
