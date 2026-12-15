"""Ağ akışı sözleşme modelleri — TDD-1 §14.2, ADR 0007, ADR 0015.

`FlowSummary`, proxy sürecinin ürettiği maskelenmiş akış özetidir; `network_flow` olayının verisi budur.
Oracle'lar ve rapor yalnızca bunu görür (ham trafik `network/flows.mitm`'dedir).
"""

from __future__ import annotations

import hashlib
import ipaddress
from collections.abc import Callable
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import Field

from aegis.core.models import ContractModel, NetworkSpec

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
FlowPart = Literal["request_url", "request_header", "request_body", "response_header", "response_body"]


class FlowCanary(ContractModel):
    """Akışta görülen bir canary ya da izlenen sır. Sırda değerin kendisi değil maske belirteci yazılır."""

    canary: str
    part: FlowPart
    name: str | None = None  # sorgu anahtarı, başlık adı ya da gövde alanı (biliniyorsa)


class FlowCredential(ContractModel):
    """Akıştaki kimlik bilgisinin yeri; değer taşımaz."""

    part: FlowPart
    name: str  # başlık, çerez, sorgu anahtarı ya da gövde alanı


class FlowReflection(ContractModel):
    """İstekteki bir değer HTML yanıtında kodlanmadan geri döndü."""

    part: FlowPart  # değerin istekteki yeri
    name: str | None = None
    value: str  # maskeli, kısaltılmış


class FlowChaos(ContractModel):
    """Araç bu yanıtı bilerek bozdu (ADR 0033). Akışın `status` ve `resp_*` alanları uygulamanın gördüğüdür;
    sunucunun özgün yanıtı buradadır."""

    rule_id: str
    effect: str
    field: str | None = None  # bozulan JSON alanı: "items[].id"
    detail: str  # "`items` alanı silindi"
    original_status: int
    original_body_size: int = 0
    original_body_excerpt: str | None = None  # en fazla 4 KB, maskeli


class ChaosPin(ContractModel):
    """Yeniden oynatmada: yalnızca bu uç noktanın yanıtı, hep aynı biçimde bozulur (ADR 0033)."""

    method: str
    host: str
    path_template: str
    rule_id: str
    field: str | None = None


class FlowSummary(ContractModel):
    flow_id: str  # N000001 — istek sırasıyla
    ts_request: float  # koşu başından saniye (events.jsonl ile aynı eksen)
    ts_response: float | None = None
    client_app: str | None = None  # WireGuard/local capture'da süreç adı bilinebilir
    scheme: Literal["http", "https"]
    host: str
    port: int
    method: str
    path: str  # sorgusuz, maskeli
    path_template: str  # /notes/{id}
    query_keys: tuple[str, ...] = ()
    query: str | None = None  # "q=a&token=***REDACTED***": maskeli, kısaltılmış
    req_headers: dict[str, str] = Field(default_factory=dict)  # küçük harf adlar, maskeli değerler
    req_body_size: int = 0
    req_body_sha256: str | None = None
    req_body_excerpt: str | None = None  # en fazla 4 KB, maskeli; ikili gövdede None
    status: int | None = None  # None → yanıt alınamadı (bkz. error)
    resp_headers: dict[str, str] = Field(default_factory=dict)
    resp_body_size: int = 0
    resp_body_sha256: str | None = None
    resp_body_excerpt: str | None = None
    error: str | None = None  # bağlantı koptu, sunucuya ulaşılamadı, yanıt tamamlanmadı...
    tls_error: str | None = None  # sunucuyla TLS kurulamadı (istemcinin reddi: technical/tls_failed_client)
    chaos: FlowChaos | None = None  # (A14) bu yanıtı araç bozdu
    # (A14) yanıt sunucudan değil: kayıttan geldi ya da kayıtta yoktu (araç 404/502 verdi)
    mocked: Literal["recording", "missing"] | None = None
    canaries: tuple[FlowCanary, ...] = ()
    credentials: tuple[FlowCredential, ...] = ()
    reflections: tuple[FlowReflection, ...] = ()

    @property
    def content_type(self) -> str:
        return media_type(self.resp_headers.get("content-type", ""))


class NetworkCapture(Protocol):
    """Motorun ağ yakalamaya bakışı (ADR 0029). `network.ProxyManager` yapısal olarak karşılar: motor
    `network` paketini import edemez (K9). Hiçbir çağrı koşuyu süresiz bekletmez."""

    def start(self) -> NetworkSpec: ...

    def watch_strings(self, values: tuple[str, ...]) -> None: ...

    def drain(self) -> tuple[list[FlowSummary], list[dict[str, Any]]]:
        """Son çağrıdan beri biten akışlar ve teknik bildirimler. BLOKLAMAZ."""
        ...

    def set_chaos(self, active: bool) -> None:
        """Yanıtları bozmayı açar ya da kapatır; kaos kuralları verilmediyse etkisizdir."""
        ...

    def stop(self) -> str: ...

    def summarize(self, skip_host: Callable[[str], bool]) -> dict[str, Any]:
        """`stop()` sonrası: uç nokta haritasını ve OpenAPI belgesini yazar; `flows`, `endpoints`, `hosts`."""
        ...


class TrafficOwner(StrEnum):
    APP = "app"
    SYSTEM = "system"  # Google servisleri, bağlantı denetimi
    FOREIGN = "foreign_app"  # önde başka bir uygulama varken geldi (ör. tarayıcı)
    UNKNOWN = "unknown"  # uygulama mı başka bir süreç mi ayırt edilemedi
    TOOL = "tool"  # aracın yönlendirme denemeleri (`.invalid`)


class CaptureStatus(StrEnum):
    """Yakalama gerçekten çalışıyor mu (TDD-2 §7.4)?"""

    VERIFIED = "verified"
    PARTIAL = "partial"
    REJECTED = "rejected"
    HTTP_ONLY = "http_only"
    NO_TRAFFIC = "no_traffic"

    @property
    def label(self) -> str:
        return _STATUS_LABELS[self.value]


_STATUS_LABELS = {
    "verified": "doğrulandı",
    "partial": "kısmen (bazı adresler reddetti)",
    "rejected": "reddedildi",
    "http_only": "yalnızca düz HTTP görüldü",
    "no_traffic": "akış yok",
}

# Emülatörde ölçüldü (API 34): bekleyen cihazda da bu adreslere istek gidiyor.
_SYSTEM_SUFFIXES = (
    "google.com",
    "googleapis.com",
    "gstatic.com",
    "gvt1.com",
    "gvt2.com",
    "android.com",
    "googleadservices.com",
    "doubleclick.net",
)


def is_system_host(host: str) -> bool:
    name = host.lower().rstrip(".")
    return any(name == suffix or name.endswith("." + suffix) for suffix in _SYSTEM_SUFFIXES)


def is_local_host(host: str) -> bool:
    """Geliştirme sunucusu ya da yerel ağ adı: cihazda bu adreslere hedef uygulamadan başkası bağlanmaz.
    Noktasız ad (`http://aegis/`) internette çözülmez, yalnızca yerel ağda; çoğu zaman da kullanıcının adres
    çubuğuna yazdığı sözcüktür (A17 körlemesine tur: keşfin tarayıcıya yazdığı metin)."""
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        name = host.lower().rstrip(".")
        return name == "localhost" or (bool(name) and "." not in name and ":" not in name)


def tunnel_name(package: str) -> str:
    """WireGuard istemcisindeki tünelin adı (en çok 15 karakter). Uygulama başına ayrı: yapılandırma yalnızca
    o uygulamayı tünele alır."""
    return "aegis-" + hashlib.sha256(package.encode()).hexdigest()[:6]


def is_tool_host(host: str) -> bool:
    return host.lower().rstrip(".").endswith(".invalid")  # RFC 2606: gerçek bir sunucu olamaz


def media_type(content_type: str) -> str:
    """`application/json; charset=utf-8` → `application/json`."""
    return content_type.split(";", 1)[0].strip().lower()


def netloc(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
