"""`aegis net record` — yalnızca trafik kaydı ve uç nokta haritası (TDD-1 §18.3, ADR 0007).

Proxy'yi açar, süre dolana ya da Ctrl+C'ye kadar kaydeder, sonunda `endpoint_map.json` ve `openapi.json`
üretir. Çıktı sıradan bir koşu dizinidir (`mode: net_record`). Uygulamayı proxy'ye yönlendirmek şimdilik
kullanıcıdadır; cihazın otomatik ayarlanması A13.2'de gelir.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer

from aegis import __version__
from aegis.cli.commands.run import write_run_manifest
from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig, config_sha256, load_config
from aegis.core.errors import AegisError, ExitCode, ProxyError, exit_code_for
from aegis.core.events import EventWriter
from aegis.core.models import SCHEMA_VERSION, Platform
from aegis.core.network import FlowSummary
from aegis.core.rundir import RunDir, create_run_dir
from aegis.network.endpoint_map import EndpointMap
from aegis.network.outputs import write_network_outputs
from aegis.network.proxy_manager import INSTALL_HINT, ProxyManager, network_available

app = typer.Typer(help="Ağ trafiği kaydı ve uç nokta haritası.", no_args_is_help=True)

POLL_S = 0.2
MODE = "net_record"


@app.callback()
def _root() -> None:
    """Ağ komutları."""


@app.command("record")
def record(
    port: Annotated[
        int | None, typer.Option("--port", help="Proxy portu (network.port); doluysa sıradaki boş port.")
    ] = None,
    duration: Annotated[
        float | None, typer.Option("--duration", "-d", help="Süre (sn). Verilmezse Ctrl+C'ye kadar.")
    ] = None,
    out: Annotated[
        Path | None, typer.Option("--out", "-o", help="Rapor kök dizini (run.output_dir).")
    ] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", "-c", help="Ek yapılandırma dosyası.")
    ] = None,
    ca_dir: Annotated[
        Path | None, typer.Option("--ca-dir", help="Proxy CA dizini (varsayılan ~/.aegis/mitm-ca).")
    ] = None,
    upstream_insecure: Annotated[
        bool,
        typer.Option(
            "--upstream-insecure",
            help="Sunucu sertifikasını doğrulama (yalnızca kendi imzalı geliştirme sunucuları için).",
        ),
    ] = False,
) -> None:
    """Proxy'den geçen HTTP(S) trafiğini kaydeder; uç nokta haritası ve OpenAPI belgesi üretir."""
    try:
        config = load_config(
            {
                "network.port": port,
                "network.upstream_insecure": upstream_insecure or None,
                "run.output_dir": str(out) if out else None,
            },
            config_file,
        )
        code = _record(config, duration, ca_dir)
    except AegisError as exc:
        typer.echo(f"hata: {exc}", err=True)
        raise typer.Exit(exit_code_for(exc)) from exc
    raise typer.Exit(code)


def _record(config: RunConfig, duration: float | None, ca_dir: Path | None) -> int:
    if not network_available():  # koşu dizini oluşturmadan önce
        raise ProxyError(INSTALL_HINT)
    run_dir = create_run_dir(Path(config.run.output_dir), MODE, datetime.now(UTC))
    write_run_manifest(
        run_dir, config, Path(), Platform.ANDROID, 0, {"mode": MODE, "artifact": None, "platform": None}
    )
    clock = SystemClock()
    with EventWriter(run_dir.events_path, clock) as writer:
        manager = ProxyManager(
            run_dir.network_dir,
            port=config.network.port,
            ca_dir=ca_dir,
            epoch=time.time(),  # olay günlüğünün sıfırıyla aynı an
            keep_raw=config.network.record_offline_mock,
            upstream_insecure=config.network.upstream_insecure,
            redaction_patterns=config.redaction.patterns,
            secret_values=config.secret_values(),
        )
        writer.write(
            "run_started",
            {
                "master_seed": 0,
                "schema_version": SCHEMA_VERSION,
                "tool_version": __version__,
                "config_sha256": config_sha256(config),
                "mode": MODE,
                "duration_s": duration,
            },
        )
        session = _Session(writer, manager)
        reason = "error"
        try:
            spec = manager.start()
            writer.write(
                "technical", {"name": "proxy_started", "host": spec.proxy_host, "port": spec.proxy_port}
            )
            typer.echo(f"proxy dinliyor: http://{spec.proxy_host}:{spec.proxy_port}")
            typer.echo(f"HTTPS için istemcinin güvenmesi gereken CA: {spec.ca_cert_path}")
            typer.echo("kayıt sürüyor" + ("" if duration else " (bitirmek için Ctrl+C)"))
            reason = session.run(clock, duration)
        finally:
            outcome = manager.stop()
            session.drain()
            writer.write("technical", {"name": "proxy_stopped", "outcome": outcome})
            endpoints = write_network_outputs(run_dir.network_dir, "AegisLocal ağ kaydı", manager.sessions)
            writer.write(
                "run_finished",
                {
                    "reason": reason,
                    "actions": 0,
                    "findings": 0,
                    "network": _summary(endpoints, session.tls_rejected),
                },
            )
    _print_summary(endpoints, run_dir, config.network.record_offline_mock)
    return int(ExitCode.TOOL_ERROR) if reason == "proxy_died" else int(ExitCode.OK)


class _Session:
    """Proxy'den gelenleri olay günlüğüne aktarır."""

    def __init__(self, writer: EventWriter, manager: ProxyManager) -> None:
        self._writer = writer
        self._manager = manager
        self.tls_rejected = False

    def run(self, clock: SystemClock, duration: float | None) -> str:
        """Bitiş nedeni: duration_elapsed | stopped (Ctrl+C) | proxy_died."""
        end = clock.now() + duration if duration is not None else None
        try:
            while end is None or clock.now() < end:
                if self.drain():
                    return "proxy_died"
                clock.sleep(POLL_S)
        except KeyboardInterrupt:
            return "stopped"
        return "duration_elapsed"

    def drain(self) -> bool:
        """Proxy öldüyse True."""
        flows, notices = self._manager.drain()
        for flow in flows:
            self._writer.write("network_flow", {"flow": flow.model_dump(mode="json")})
            typer.echo(f"  {flow_line(flow)}")
        died = False
        for notice in notices:
            event = self._writer.emit("technical", notice)
            host = notice.get("host")
            if notice["name"] == "proxy_died":
                died = True
                typer.echo(f"ağ yakalama kesildi (t={event.ts:.1f} sn): proxy süreci öldü", err=True)
            elif notice["name"] == "tls_failed_client" and notice.get("confirmed"):
                self.tls_rejected = True
                typer.echo(
                    f"  TLS reddedildi: {host} — istemci proxy CA'sına güvenmiyor"
                    + ("; bu adres artık çözülmeden geçirilecek" if notice.get("passthrough") else ""),
                    err=True,
                )
            elif notice["name"] == "tls_failed_server":
                typer.echo(f"  sunucu sertifikası geçersiz: {host}: {notice.get('error')}", err=True)
        return died


def flow_line(flow: FlowSummary) -> str:
    result = str(flow.status) if flow.status is not None else f"yanıt yok ({flow.error})"
    return f"{flow.method} {flow.scheme}://{flow.host}:{flow.port}{flow.path} → {result}"


def _summary(endpoints: EndpointMap, tls_rejected: bool) -> dict[str, Any]:
    decrypted = any(e.scheme == "https" for e in endpoints.endpoints)
    return {
        "flows": endpoints.flows,
        "endpoints": len(endpoints.endpoints),
        "hosts": endpoints.hosts,
        "https_status": "doğrulandı" if decrypted else "reddedildi" if tls_rejected else "HTTPS akışı yok",
    }


def _print_summary(endpoints: EndpointMap, run_dir: RunDir, raw: bool) -> None:
    typer.echo(f"kayıt bitti: {endpoints.flows} akış, {len(endpoints.endpoints)} uç nokta")
    for endpoint in endpoints.endpoints:
        statuses = ", ".join(f"{status}×{count}" for status, count in endpoint.statuses.items())
        typer.echo(
            f"  {endpoint.method:<6} {endpoint.scheme}://{endpoint.host}:{endpoint.port}"
            f"{endpoint.path_template}  [{statuses}]"
        )
    typer.echo(f"çıktı: {run_dir.network_dir}")
    if raw and endpoints.flows:
        typer.echo(
            "not: flows.mitm maskelenmez, gerçek parola ve token içerir; paylaşmayın "
            "(kapatmak için network.record_offline_mock: false)"
        )
