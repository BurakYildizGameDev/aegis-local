"""Kapsam dosyası ve ScopeGuard — TDD-1 §18.2, TDD-2 §5 kural 6, altın kural K8.

Ağ üzerinden aktif test (IDOR, yeniden oynatma) yalnızca `scope.yaml` izin listesindeki hostlara
ve doldurulmuş bir yetki beyanıyla yapılır. `ScopeGuard.check(url)` ağ katmanının en altında
her istekten önce çağrılır; ihlalde `ScopeViolation` fırlatır ve koşu durur.

Host deseni biçimleri:
    api.example.com          tam ad (büyük/küçük harf duyarsız)
    *.example.com            alt alan adları (example.com'un kendisi DEĞİL)
    127.0.0.1  /  ::1        IP adresi
    10.0.0.0/8               CIDR bloğu
    127.0.0.1:8000           yalnızca bu port (desenin herhangi bir biçimine `:port` eklenebilir;
                             IPv6 için köşeli parantez: [::1]:8000)
`denied_hosts` her zaman önceliklidir.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import os
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from pydantic import Field, ValidationError, field_validator

from aegis.core.config import resolve_env_refs
from aegis.core.errors import ConfigError, ScopeViolation
from aegis.core.models import ContractModel

_DEFAULT_PORTS = {"http": 80, "https": 443}


class Authorization(ContractModel):
    statement: str = ""
    owner: str = ""
    date: dt.date | None = None

    @property
    def is_complete(self) -> bool:
        return bool(self.statement.strip() and self.owner.strip() and self.date)


class ScopeTargets(ContractModel):
    apps: tuple[str, ...] = ()


class ActiveTests(ContractModel):
    authz: bool = False
    allow_mutating_methods: bool = False
    max_requests: int = Field(default=300, ge=0)
    rate_limit_rps: float = Field(default=2.0, gt=0)


class ScopeNetwork(ContractModel):
    allowed_hosts: tuple[str, ...] = ()
    denied_hosts: tuple[str, ...] = ()
    active_tests: ActiveTests = Field(default_factory=ActiveTests)

    @field_validator("allowed_hosts", "denied_hosts")
    @classmethod
    def _valid_patterns(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        for pattern in v:
            HostPattern.parse(pattern)
        return v


class ScopeSession(ContractModel):
    """Bir kullanıcının istek başlıkları: `{Authorization: "Bearer ${env:AEGIS_TOKEN_A}"}`. Değerler
    yalnızca `allowed_hosts`'a gider."""

    headers: dict[str, str] = Field(default_factory=dict, repr=False)


class ScopeSessions(ContractModel):
    user_a: ScopeSession | None = None
    user_b: ScopeSession | None = None


class ScopeConfig(ContractModel):
    schema_version: int = 1
    authorization: Authorization = Field(default_factory=Authorization)
    targets: ScopeTargets = Field(default_factory=ScopeTargets)
    network: ScopeNetwork = Field(default_factory=ScopeNetwork)
    sessions: ScopeSessions = Field(default_factory=ScopeSessions)

    def session_headers(self, user: str, env: Mapping[str, str] | None = None) -> dict[str, str]:
        """Kullanıcının başlıkları, `${env:}` çözülmüş. Dosya okunurken değil kullanılırken çözülür: kapsam
        dosyası yetkilendirme testi olmayan koşularda da okunur."""
        session: ScopeSession | None = getattr(self.sessions, user)
        if session is None:
            return {}
        values = os.environ if env is None else env
        resolved, _ = resolve_env_refs(dict(session.headers), values, ("sessions", user, "headers"))
        return dict(resolved)


def load_scope(path: Path) -> ScopeConfig:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError as exc:
        raise ConfigError(f"kapsam dosyası bulunamadı: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: YAML ayrıştırılamadı: {exc}") from exc
    try:
        return ScopeConfig.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise ConfigError(f"{path}: geçersiz kapsam dosyası: {details}") from exc


class HostPattern:
    """Tek bir host deseni (bkz. modül belgesi)."""

    def __init__(self, raw: str, host: str, port: int | None) -> None:
        self.raw = raw
        self.port = port
        self.wildcard_suffix: str | None = None
        self.network: ipaddress.IPv4Network | ipaddress.IPv6Network | None = None
        self.exact: str | None = None
        if host.startswith("*."):
            self.wildcard_suffix = host[1:].rstrip(".")  # ".example.com" (sondaki nokta normalize)
        elif "/" in host:
            self.network = ipaddress.ip_network(host, strict=False)
        else:
            self.exact = _normalize_host(host)

    @classmethod
    def parse(cls, raw: str) -> HostPattern:
        text = raw.strip().lower()
        if not text or "://" in text:
            raise ValueError(f"geçersiz host deseni: {raw!r} (şema yazmayın)")
        host, port = text, None
        if text.startswith("["):  # [::1]:8000
            end = text.find("]")
            if end == -1:
                raise ValueError(f"geçersiz host deseni: {raw!r}")
            host, rest = text[1:end], text[end + 1 :]
            if rest:
                port = _parse_port(rest.removeprefix(":"), raw)
        elif text.count(":") == 1:  # host:port (IPv6 değil)
            host, port_text = text.split(":")
            port = _parse_port(port_text, raw)
        if "*" in host and not (host.startswith("*.") and "*" not in host[2:]):
            raise ValueError(f"joker yalnızca en başta '*.' olarak kullanılabilir: {raw!r}")
        try:
            return cls(raw, host, port)
        except ValueError as exc:
            raise ValueError(f"geçersiz host deseni {raw!r}: {exc}") from exc

    def matches(self, host: str, port: int) -> bool:
        if self.port is not None and self.port != port:
            return False
        if self.wildcard_suffix is not None:
            return host.endswith(self.wildcard_suffix) and len(host) > len(self.wildcard_suffix)
        if self.network is not None:
            try:
                return ipaddress.ip_address(host) in self.network
            except ValueError:
                return False
        return host == self.exact


class ScopeGuard:
    """Aktif ağ isteklerinin tek kapısı. Kural: `check()` çağrılmadan istek gönderilmez."""

    def __init__(self, scope: ScopeConfig) -> None:
        self.scope = scope
        self._allowed = [HostPattern.parse(p) for p in scope.network.allowed_hosts]
        self._denied = [HostPattern.parse(p) for p in scope.network.denied_hosts]

    def check(self, url: str) -> None:
        """İzinliyse sessizce döner; değilse `ScopeViolation`."""
        if not self.scope.authorization.is_complete:
            raise ScopeViolation(
                "yetki beyanı eksik (scope.yaml → authorization: statement, owner, date); "
                "aktif test başlatılamaz"
            )
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in _DEFAULT_PORTS:
            raise ScopeViolation(f"yalnızca http/https desteklenir: {url!r}")
        if not parts.hostname:
            raise ScopeViolation(f"URL'de host yok: {url!r}")
        host = _normalize_host(parts.hostname)
        try:
            port = parts.port or _DEFAULT_PORTS[scheme]
        except ValueError as exc:
            raise ScopeViolation(f"geçersiz port: {url!r}") from exc
        for pattern in self._denied:
            if pattern.matches(host, port):
                raise ScopeViolation(f"{host}:{port} yasak listede ({pattern.raw})")
        if not any(p.matches(host, port) for p in self._allowed):
            raise ScopeViolation(f"{host}:{port} kapsam dışında (allowed_hosts'ta yok)")

    def is_allowed(self, url: str) -> bool:
        try:
            self.check(url)
        except ScopeViolation:
            return False
        return True


def _normalize_host(host: str) -> str:
    host = host.strip().lower().rstrip(".")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return host


def _parse_port(text: str, raw: str) -> int:
    if not text.isdigit() or not 0 < int(text) < 65536:
        raise ValueError(f"geçersiz port {text!r}: {raw!r}")
    return int(text)
