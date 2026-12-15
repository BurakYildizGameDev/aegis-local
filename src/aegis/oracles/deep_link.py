"""Deep link açık yönlendirme oracle'ı — TDD-2 §9.4, §11 (DL-REDIR-001), ADR 0027.

Bileşen fuzzer'ı deep link'e, hiçbir yerde var olmayan ayrılmış bir dış adres taşıyan parametreler ekler
(`params.redirect_host`). Uygulama bu host'a yöneliyorsa parametre doğrulanmadan kullanılmıştır. İki kanal:

- **external**: hedef uygulama o adresi dış uygulamada açtı (`left_target_app`, `source: activity_start`;
  sürücü, başlatanın hedef uygulama olduğunu sistem kaydındaki kullanıcı kimliğinden doğrular),
- **webview**: uygulama içi web görünümü adresi yüklemeye çalıştı (ekranda adres + ağ hatası metni).

Host yalnızca aracın gönderdiği adreste geçtiği için güven CONFIRMED'dır. Kendi hata sayfasını gösteren
web görünümleri bu kanaldan görülemez (ağ yakalama, A13). Host metinde bir adresin **host'u** olarak
görünmelidir: tarayıcılar verilen adresi açar ve hata sayfası o adresi yazar; yönlendirme host'u orada
yalnızca kodlanmış sorgu parametresinin içindedir (A17 körlemesine tur: iki tarayıcı).
"""

from __future__ import annotations

from typing import Any, ClassVar
from urllib.parse import urlsplit

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory, component_link
from aegis.oracles.base import Oracle, OracleContext

RULE = "DL-REDIR-001"
NET_ERROR = "net::ERR_"
EVIDENCE = ("screenshot_now", "log_window:-5s:+2s")
# kanal → (başlık, açıklama, MASVS)
_CHANNELS = {
    "external": ("dış uygulamada", "dış bir uygulamada (ör. tarayıcı) açıldı", "MASVS-PLATFORM-1"),
    "webview": ("uygulama içinde", "uygulamanın kendi web görünümünde yüklendi", "MASVS-PLATFORM-2"),
}


class DeepLinkRedirectOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        component: dict[str, Any] = event.data.get("component") or {}
        host = str(component.get("redirect_host") or "")
        channel = self._channel(event, host) if host else None
        if channel is None:
            return []
        name = str(component.get("name"))
        where, what, masvs = _CHANNELS[channel]
        who = (
            "Bir web sayfası ya da başka bir uygulama" if component.get("browsable") else "Başka bir uygulama"
        )
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Deep link, verilen adresi {where} açıyor: {name.rsplit('.', 1)[-1]}",
                category=FindingCategory.DYNAMIC_SECURITY,
                confidence=Confidence.CONFIRMED,
                fingerprint_key=f"{name}|{channel}",
                description=(
                    f"`{name}` {component.get('input')} ile açıldı; parametredeki adres (`{host}`) "
                    f"doğrulanmadan {what}. {who} böyle bir bağlantıyla kullanıcıyı, uygulamadan geliyormuş "
                    "gibi görünen sahte bir siteye götürebilir. Yalnızca bilinen host'lara izin verin."
                ),
                related_seqs=(event.seq,),
                evidence_requests=EVIDENCE,
                cwe="CWE-601",
                masvs=masvs,
                origin="deep_link",
                link_key=component_link(name),
                extra={"channel": channel, "component": component},
            )
        ]

    @staticmethod
    def _channel(event: RunEvent, host: str) -> str | None:
        if event.kind == "device_event":
            meta = (event.data.get("event") or {}).get("metadata") or {}
            opened = meta.get("source") == "activity_start" and meta.get("host") == host
            return "external" if opened else None
        if event.kind == "screen_observed" and event.data.get("is_target_app"):
            texts = [str(t) for t in event.data.get("texts") or ()]
            if any(_shows_host(t, host) for t in texts) and any(NET_ERROR in t for t in texts):
                return "webview"
        return None


def _shows_host(text: str, host: str) -> bool:
    """Metinde `host`'a giden bir adres ya da çıplak host var mı? Sorgu parametresinde geçmesi sayılmaz."""
    for token in text.split():
        token = token.strip("\"'()<>[],;")
        if token.lower().startswith(host):
            return True
        if "://" in token:
            try:
                if urlsplit(token).hostname == host:
                    return True
            except ValueError:
                continue
    return False
