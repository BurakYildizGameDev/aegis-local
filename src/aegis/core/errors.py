"""Hata hiyerarşisi ve çıkış kodları — TDD-2 §5 "Hata Hiyerarşisi", TDD-1 §18.3."""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0  # eşik üstü bulgu yok
    FINDINGS = 1  # eşik üstü bulgu var (--fail-on)
    TOOL_ERROR = 2  # araç hatası (rapor üretilemedi vb.)
    CONFIG_ERROR = 3  # geçersiz yapılandırma
    PREFLIGHT_BLOCKED = 4  # preflight blocker
    INTERRUPTED = 130  # kullanıcı kesmesi (Ctrl+C)


class AegisError(Exception):
    """Tüm AegisLocal hatalarının kökü."""


class ConfigError(AegisError):
    """Geçersiz yapılandırma → çıkış kodu 3."""


class ScopeViolation(AegisError):
    """Kapsam dışı hedefe istek girişimi → koşu anında durur."""


class PreflightFailed(AegisError):
    """Blocker kontrol başarısız → çıkış kodu 4."""


class DriverError(AegisError):
    """Sürücü kaynaklı hataların kökü."""


class DeviceUnavailable(DriverError):
    """Cihaz koptu → yeniden bağlanmayı dene, olmazsa bitir."""


class DriverTimeout(DriverError):
    """Sürücü çağrısı süre aşımı → kurtarma politikası."""


class InstallFailed(DriverError):
    """Uygulama kurulamadı. `code`: INSTALL_FAILED_* kodu (biliniyorsa)."""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class NotLaunchable(DriverError):
    """Uygulamanın başlatılabilir ekranı yok (ör. yalnızca hızlı ayar kutucuğu, duvar kâğıdı, klavye):
    dinamik keşif yapılamaz. Araç hatası değil, uygulamanın özelliği (A17 körlemesine tur)."""


class AppNotRunning(DriverError):
    """Hedef uygulama çalışmıyor → kurtarma: RESTART."""


class ProxyError(AegisError):
    """Ağ proxy'si (mitmproxy süreci) hatası."""


class ReplayDivergence(AegisError):
    """Replay sırasında ekran beklenenden farklı."""


def exit_code_for(exc: BaseException) -> int:
    """Bir istisnanın CLI çıkış kodunu döndürür."""
    if isinstance(exc, KeyboardInterrupt):
        return ExitCode.INTERRUPTED
    if isinstance(exc, ConfigError):
        return ExitCode.CONFIG_ERROR
    if isinstance(exc, PreflightFailed):
        return ExitCode.PREFLIGHT_BLOCKED
    return ExitCode.TOOL_ERROR
