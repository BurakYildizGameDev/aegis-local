"""Ağ oracle'larının ortak yardımcıları — ADR 0030."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qsl

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence
from aegis.core.network import FlowSummary, TrafficOwner


def app_flow(event: RunEvent) -> FlowSummary | None:
    """Hedef uygulamanın akışı. Öndeki başka uygulamanın (ör. tarayıcı) trafiği bulgu üretmez."""
    if event.kind != "network_flow" or event.data.get("owner") != TrafficOwner.APP.value:
        return None
    return FlowSummary.model_validate(event.data["flow"])


def server_flow(event: RunEvent) -> FlowSummary | None:
    """Yanıtını gerçekten sunucunun verdiği akış. Aracın bozduğu (ağ kaosu) ya da kayıttan verdiği yanıt
    sunucunun kusurunu göstermez."""
    flow = app_flow(event)
    return flow if flow is not None and flow.chaos is None and flow.mocked is None else None


def owner_confidence(event: RunEvent, base: Confidence = Confidence.CONFIRMED) -> Confidence:
    """Düz HTTP'de akışın uygulamaya ait olduğu kesin değilse (adres APK'da yok) güven bir düşer."""
    if event.data.get("certain") or base is not Confidence.CONFIRMED:
        return base
    return Confidence.LIKELY


def endpoint(flow: FlowSummary) -> str:
    default = 443 if flow.scheme == "https" else 80
    port = "" if flow.port == default else f":{flow.port}"
    return f"{flow.method} {flow.scheme}://{flow.host}{port}{flow.path_template}"


def endpoint_key(flow: FlowSummary) -> str:
    return f"{flow.method}|{flow.host}|{flow.path_template}"


def request_values(flow: FlowSummary) -> set[str]:
    """İsteğin (maskeli) sorgu ve gövde alanlarının değerleri."""
    values = {value for _, value in parse_qsl(flow.query or "", keep_blank_values=True)}
    body = flow.req_body_excerpt or ""
    if body[:1] in {"{", "["}:
        with contextlib.suppress(ValueError):  # 4 KB'ta kesilmiş gövde
            values.update(_strings(json.loads(body)))
    elif "=" in body:
        values.update(value for _, value in parse_qsl(body, keep_blank_values=True))
    return values - {""}


def _strings(node: Any) -> Iterator[str]:
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
        elif isinstance(current, str):
            yield current
