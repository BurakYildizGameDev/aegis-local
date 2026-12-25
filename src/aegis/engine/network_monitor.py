"""Yakalanan trafiğin sahibi ve yakalamanın durumu — TDD-2 §7.4, ADR 0029.

Android'in proxy ayarı küreseldir: Google servislerinin ve öndeki tarayıcının trafiği de proxy'den geçer ve
hangi uygulamadan geldiği bağlantıdan anlaşılmaz. Bu ayrım yapılmazsa her koşuda `www.google.com`'un CA'yı
reddetmesi hedef uygulamanın hatası gibi görünürdü.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any

from aegis.core.network import (
    CaptureStatus,
    FlowSummary,
    TrafficOwner,
    is_local_host,
    is_system_host,
    is_tool_host,
)


class NetworkMonitor:
    def __init__(self, declared_hosts: Iterable[str] = (), exclusive: bool = False) -> None:
        self._exclusive = exclusive  # WireGuard tüneli: yalnızca hedef uygulamanın trafiği gelir (ADR 0032)
        self._declared = {h.lower() for h in declared_hosts}  # statik analizin APK'da bulduğu adresler
        self.app_offline = False  # uygulamanın ağ izni yok: gelen trafik cihazdaki başka süreçlerindir
        self.flows = 0
        self.decrypted: set[str] = set()
        self.rejected: set[str] = set()
        self.unattributed: set[str] = set()
        self.server_errors: set[str] = set()
        self._undecided: list[dict[str, Any]] = []
        self._window_closed = False
        self.ignored: Counter[str] = Counter()

    def owner(self, host: str, foreign: bool, decrypted: bool = False) -> TrafficOwner:
        """`foreign`: bu sırada önde başka bir uygulama vardı."""
        if is_tool_host(host):
            return TrafficOwner.TOOL
        if self.app_offline:
            return TrafficOwner.SYSTEM
        if decrypted or self._certain(host):
            return TrafficOwner.APP  # proxy CA'sına yalnızca hedef uygulama güvenir
        if is_system_host(host):
            return TrafficOwner.SYSTEM
        return TrafficOwner.FOREIGN if foreign else TrafficOwner.APP

    def _certain(self, host: str) -> bool:
        return self._exclusive or host.lower() in self._declared or is_local_host(host)

    def certain(self, flow: FlowSummary) -> bool:
        """Akış kesinlikle hedef uygulamanın mı (çözülen HTTPS, APK'da geçen ya da yerel adres)?"""
        return flow.scheme == "https" or self._certain(flow.host)

    def on_flow(self, flow: FlowSummary, foreign: bool) -> TrafficOwner:
        # tls_error: istemciyle TLS kuruldu, sunucuyla kurulamadı; istek yine de çözülmüş sayılır.
        owner = self.owner(flow.host, foreign, flow.scheme == "https")
        if owner is TrafficOwner.APP:
            self.flows += 1
            if flow.scheme == "https":
                self.decrypted.add(flow.host)
        else:
            self.ignored[owner.value] += 1
        return owner

    def on_tls_failure(self, notice: dict[str, Any], foreign: bool) -> TrafficOwner | None:
        """None: sahibi doğrulama penceresinin sonunda belli olacak (`settle`)."""
        host = str(notice.get("host") or "")
        owner = self.owner(host, foreign)
        if owner is not TrafficOwner.APP:
            self.ignored[owner.value] += 1
        elif notice.get("name") == "tls_failed_server":
            self.server_errors.add(host)
        elif notice.get("confirmed"):
            if self._certain(host):
                self.rejected.add(host)
            elif self.decrypted or self._window_closed:
                return self._judge(host)
            else:
                self._undecided.append(notice)
                return None
        return owner

    def _judge(self, host: str) -> TrafficOwner:
        """APK'da geçmeyen bir adresin reddi. Uygulama CA'ya güvendiğini gösterdiyse reddeden büyük olasılıkla
        cihazdaki başka bir süreçtir; sabitleme de olabilir, ikisi ayırt edilemez."""
        if self.decrypted:
            self.unattributed.add(host)
            return TrafficOwner.UNKNOWN
        self.rejected.add(host)
        return TrafficOwner.APP

    def settle(self) -> list[tuple[dict[str, Any], TrafficOwner]]:
        """Doğrulama bitti: bekleyen retlerin sahibi. Yinelenebilir."""
        self._window_closed = True
        waiting, self._undecided = self._undecided, []
        return [(notice, self._judge(str(notice.get("host") or ""))) for notice in waiting]

    def outside_app(self, host: str) -> bool:
        """Uç nokta haritasına girmeyecek adresler (önde başka uygulama varken gelenler bilinemez)."""
        return host not in self.decrypted and self.owner(host, False) is not TrafficOwner.APP

    @property
    def status(self) -> CaptureStatus:
        if self.decrypted:
            return CaptureStatus.PARTIAL if self.rejected else CaptureStatus.VERIFIED
        if self.rejected:
            return CaptureStatus.REJECTED
        return CaptureStatus.HTTP_ONLY if self.flows else CaptureStatus.NO_TRAFFIC

    def summary(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "https_status": self.status.label,
            "rejected_hosts": sorted(self.rejected),
            "unattributed_hosts": sorted(self.unattributed),
            "server_tls_errors": sorted(self.server_errors),
            "ignored": dict(sorted(self.ignored.items())),
        }
