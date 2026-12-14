"""mitmproxy eklentisi: kaos kararını akışa uygular — TDD-1 §14.3, ADR 0033.

Kayıt eklentisinden ÖNCE çalışır: kayda uygulamanın gerçekten gördüğü yanıt girer, özgün yanıt akışın
üst verisinde (`CHAOS_KEY`) taşınır. Sunucuya giden istek değişmez.

Yalnızca ana süreç açtığında etkilidir (NET_CHAOS fazı). Kaos açılmadan önce başlamış istekler bozulmaz.
Sistem servislerinin adresleri hiç bozulmaz: cihazın bağlantı denetimi ve Google servisleri de aynı
proxy'den geçer.
"""

from __future__ import annotations

import asyncio
from typing import Any

from mitmproxy import http
from mitmproxy.net.http import status_codes

from aegis.core.network import is_system_host, is_tool_host, media_type
from aegis.network.chaos import CHAOS_KEY, ChaosEngine, DelayEffect, KillEffect, StatusEffect, Target
from aegis.network.endpoint_map import template_path
from aegis.network.flow_model import urlsplit_target

_ELIGIBLE = "aegis_chaos_eligible"


class ChaosAddon:
    def __init__(self, engine: ChaosEngine) -> None:
        self.engine = engine
        self.active = False

    def request(self, flow: http.HTTPFlow) -> None:
        host = flow.request.pretty_host
        if self.active and flow.response is None and not is_system_host(host) and not is_tool_host(host):
            flow.metadata[_ELIGIBLE] = True

    async def response(self, flow: http.HTTPFlow) -> None:
        response = flow.response
        eligible = flow.metadata.pop(_ELIGIBLE, False)
        if not (eligible and self.active) or response is None or flow.websocket is not None:
            return
        if response.stream:
            return  # gövde uygulamaya çoktan gitti (büyük dosya, video): değiştirilemez
        path = urlsplit_target(flow.request.path)[0]
        body = response.get_content(strict=False) or b""
        disruption = self.engine.decide(
            Target(
                method=flow.request.method.upper(),
                host=flow.request.pretty_host.lower(),
                path=path,
                template=template_path(path),
                content_type=media_type(response.headers.get("content-type", "")),
                body=body,
            )
        )
        if disruption is None:
            return
        effect = disruption.effect
        note: dict[str, Any] = {
            "rule_id": disruption.rule_id,
            "effect": effect.type,
            "detail": disruption.detail,
            "field": disruption.field,
            "status": response.status_code,
            "headers": [list(pair) for pair in response.headers.items(multi=True)],  # type: ignore[no-untyped-call]
            "body": body,
        }
        flow.metadata[CHAOS_KEY] = note
        if isinstance(effect, KillEffect):
            flow.kill()  # type: ignore[no-untyped-call]
            return
        if isinstance(effect, DelayEffect):
            await asyncio.sleep(effect.ms / 1000)
            return
        if isinstance(effect, StatusEffect):
            response.status_code = effect.code
            response.reason = status_codes.RESPONSES.get(effect.code, "")
            for name, value in effect.headers.items():
                response.headers[name] = value
            if effect.body[:1] in {"{", "["}:
                response.headers["content-type"] = "application/json"
        if disruption.body is not None:
            response.headers.pop("content-encoding", None)
            response.content = disruption.body
