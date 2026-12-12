"""Typer kökü. Alt komutlar ilgili fazlarda eklenir (A2: run, A3: devices/doctor, ...)."""

from typing import Annotated

import typer

from aegis import __version__
from aegis.cli.commands import payloads, schema
from aegis.cli.commands.devices import devices
from aegis.cli.commands.doctor import doctor
from aegis.cli.commands.replay import diff, minimize, replay
from aegis.cli.commands.report import report
from aegis.cli.commands.run import run
from aegis.cli.commands.static import static

app = typer.Typer(
    name="aegis",
    help="AegisLocal: yerel-öncelikli güvenlik, stres ve kaos testi orkestratörü.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(schema.app, name="schema")
app.add_typer(payloads.app, name="payloads")
app.command("run")(run)
app.command("devices")(devices)
app.command("doctor")(doctor)
app.command("report")(report)
app.command("replay")(replay)
app.command("minimize")(minimize)
app.command("diff")(diff)
app.command("static")(static)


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
    app()
