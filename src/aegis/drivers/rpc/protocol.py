"""Sürücü RPC protokolü — TDD-1 §12.3.1, Doküman 5 W-Faz 1, ADR 0040.

Bir `BaseDriver` ayrı bir süreçte ya da makinede (`aegis agent serve`) çalışır; motor onu `RpcDriverClient`
ile çağırır. Bu modül yalnızca **sözleşmeyi** tanımlar (çerçeve, mesajlar, yöntem tablosu, hata kodları);
taşıma `server.py` ve `client.py`'dedir. Ağ, soket ya da thread kodu burada yoktur.

Çerçeve: 4 bayt büyük-endian uzunluk + UTF-8 JSON gövde. Uzunluk gövdeyi okumadan önce bilinir: sınırı
(`max_message_bytes`) aşan ileti okunmadan reddedilir ve bağlantı kapanır.

Mesajlar JSON-RPC 2.0 biçimindedir (`jsonrpc`, `id`, `method`, `params` / `result` / `error`). Bağlantının ilk
mesajı `hello`'dur (token + sürümler); başarılı el sıkışmadan önce başka yöntem çağrılamaz.

Parametreler ve dönüşler core modellerinin JSON hâlidir (ADR 0002: sürücü arayüzünden yalnızca
serileştirilebilir modeller geçer). Her yöntemin parametre ve dönüş tipi `METHODS` tablosundadır; iki
taraf da aynı tabloyla doğrular, böylece yeni bir `BaseDriver` yöntemi tabloya eklenmeden RPC'den
geçemez (test bunu denetler).

Dosyalar (ekran görüntüsü, kurulacak yapı dosyası) iletide taşınmaz: paylaşılan klasör varsa yalnızca yol
gider; yoksa `file_*` yöntemleriyle parçalı aktarılır. Sunucu yalnızca kendi ürettiği `file_id`'leri tanır,
istemcinin verdiği yolu hiçbir zaman açmaz (yol geçişi yok).
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Final

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from aegis.core.canary import StorageScan
from aegis.core.errors import (
    AegisError,
    AppNotRunning,
    DeviceUnavailable,
    DriverError,
    DriverTimeout,
    InstallFailed,
    NotLaunchable,
    PreflightFailed,
)
from aegis.core.models import (
    Action,
    ActionResult,
    AppInfo,
    AppLogLine,
    Capability,
    ContractModel,
    DeviceEvent,
    DeviceInfo,
    EntryPoints,
    NetworkSpec,
    Platform,
    PreflightReport,
    ResetLevel,
    ScreenState,
    TelemetrySnapshot,
)

PROTOCOL_VERSION: Final = 1
JSONRPC: Final = "2.0"
HEADER = struct.Struct(">I")
DEFAULT_MAX_MESSAGE_BYTES: Final = 16 * 1024 * 1024
# Parçalı dosya aktarımında tek parça (base64'ten önce). Sınırın çok altında: base64 + JSON zarfı sığar.
FILE_CHUNK_BYTES: Final = 1024 * 1024
TOKEN_MIN_LENGTH: Final = 32

# Sürücü çağrısının ajandaki üst süresi. Kurulum (APK, CA, VPN) ve sıfırlama uzun sürebilir. İstemci
# soket süresini bunun üstüne `CLIENT_MARGIN_S` ekleyerek kurar: zaman aşımını önce ajan bildirir.
DEFAULT_CALL_TIMEOUT_S: Final = 120.0
# configure ajan tarafında cihazı seçer ve gerekirse emülatörü açar (açılış süresi + kurulum).
SLOW_CALL_TIMEOUTS_S: Final[dict[str, float]] = {
    "configure": 900.0,
    "setup": 900.0,
    "teardown": 300.0,
    "reset_app_state": 300.0,
}
CLIENT_MARGIN_S: Final = 30.0
# El sıkışma bu sürede bitmeli; sonra bağlantı bu kadar sessiz kalırsa kopmuş sayılır ve yeri boşalır.
HANDSHAKE_TIMEOUT_S: Final = 10.0
IDLE_TIMEOUT_S: Final = 300.0


def call_timeout_s(method: str, default: float = DEFAULT_CALL_TIMEOUT_S) -> float:
    return max(default, SLOW_CALL_TIMEOUTS_S.get(method, 0.0))


# ---------------------------------------------------------------- hata kodları
class ErrorCode(IntEnum):
    """JSON-RPC 2.0 standart kodları ve AegisLocal'ın sunucu tanımlı aralığı (-32000 … -32099)."""

    PARSE_ERROR = -32700
    INVALID_REQUEST = -32600
    METHOD_NOT_FOUND = -32601
    INVALID_PARAMS = -32602
    INTERNAL_ERROR = -32603
    # Bağlantı ve el sıkışma
    UNAUTHORIZED = -32001  # token yanlış ya da el sıkışma yapılmadı
    VERSION_MISMATCH = -32002  # protokol sürümü uyumsuz
    BUSY = -32003  # sunucuda başka bir istemci bağlı
    MESSAGE_TOO_LARGE = -32004
    # Sürücü hataları (core/errors.py ile birebir)
    DRIVER_ERROR = -32010
    DEVICE_UNAVAILABLE = -32011
    DRIVER_TIMEOUT = -32012
    INSTALL_FAILED = -32013
    APP_NOT_RUNNING = -32014
    PREFLIGHT_FAILED = -32015
    NOT_LAUNCHABLE = -32016  # başlatıcı etkinliği yok: koşu not_launchable ile biter
    FILE_NOT_FOUND = -32020  # bilinmeyen ya da süresi geçmiş file_id


# Alt sınıf önce: `isinstance` sırası önemli (DeviceUnavailable bir DriverError'dur).
_ERROR_CLASSES: tuple[tuple[type[AegisError], ErrorCode], ...] = (
    (DeviceUnavailable, ErrorCode.DEVICE_UNAVAILABLE),
    (DriverTimeout, ErrorCode.DRIVER_TIMEOUT),
    (InstallFailed, ErrorCode.INSTALL_FAILED),
    (AppNotRunning, ErrorCode.APP_NOT_RUNNING),
    (NotLaunchable, ErrorCode.NOT_LAUNCHABLE),
    (PreflightFailed, ErrorCode.PREFLIGHT_FAILED),
    (DriverError, ErrorCode.DRIVER_ERROR),
)


class RpcError(AegisError):
    """Protokol düzeyindeki hata (sürücüden gelmeyen): yetki, sürüm, biçim, bilinmeyen yöntem."""

    def __init__(self, code: ErrorCode, message: str, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data or {}


def error_for(exc: BaseException) -> tuple[ErrorCode, dict[str, Any]]:
    """Sunucu tarafı: istisna → (kod, ek veri). Tanınmayan istisna INTERNAL_ERROR olur; tür adı yazılır,
    stack trace karşı tarafa gönderilmez."""
    if isinstance(exc, RpcError):
        return exc.code, dict(exc.data)
    for cls, code in _ERROR_CLASSES:
        if isinstance(exc, cls):
            data: dict[str, Any] = {"type": cls.__name__}
            if isinstance(exc, InstallFailed) and exc.code:
                data["install_code"] = exc.code
            return code, data
    return ErrorCode.INTERNAL_ERROR, {"type": type(exc).__name__}


def exception_for(code: int, message: str, data: dict[str, Any] | None = None) -> AegisError:
    """İstemci tarafı: hata nesnesi → aynı türden istisna. Motor uzak sürücüyü yerel gibi ele alır."""
    data = data or {}
    for cls, known in _ERROR_CLASSES:
        if code == known:
            if cls is InstallFailed:
                return InstallFailed(message, data.get("install_code"))
            return cls(message)
    try:
        return RpcError(ErrorCode(code), message, data)
    except ValueError:
        return RpcError(ErrorCode.INTERNAL_ERROR, message, {**data, "code": code})


# ---------------------------------------------------------------- çerçeve
def encode_frame(message: dict[str, Any], max_bytes: int = DEFAULT_MAX_MESSAGE_BYTES) -> bytes:
    body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) > max_bytes:
        raise RpcError(ErrorCode.MESSAGE_TOO_LARGE, f"ileti {len(body)} bayt, sınır {max_bytes}")
    return HEADER.pack(len(body)) + body


def frame_length(header: bytes, max_bytes: int = DEFAULT_MAX_MESSAGE_BYTES) -> int:
    """Başlıktan gövde uzunluğu; sınırı aşıyorsa gövde OKUNMADAN hata."""
    (length,) = HEADER.unpack(header)
    if length > max_bytes:
        raise RpcError(ErrorCode.MESSAGE_TOO_LARGE, f"ileti {length} bayt, sınır {max_bytes}")
    return int(length)


def decode_body(body: bytes) -> dict[str, Any]:
    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RpcError(ErrorCode.PARSE_ERROR, f"geçersiz JSON: {exc}") from exc
    if not isinstance(message, dict) or message.get("jsonrpc") != JSONRPC:
        raise RpcError(ErrorCode.INVALID_REQUEST, "JSON-RPC 2.0 nesnesi değil")
    return message


def request(msg_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC, "id": msg_id, "method": method, "params": params}


def response(msg_id: int | None, result: Any) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC, "id": msg_id, "result": result}


def error_response(msg_id: int | None, code: ErrorCode, message: str, data: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC, "id": msg_id, "error": {"code": int(code), "message": message, "data": data}}


# ---------------------------------------------------------------- el sıkışma
class AgentInfo(ContractModel):
    """Ajanın çalıştığı makine (Doküman 5 §1: sürüm, sürüm türü, mimari). Windows'ta ürün adı değil build
    numarası esastır: kayıt defteri Windows 11'de de "Windows 10" der."""

    os: str  # platform.system(): "Windows", "Linux", "Darwin"
    os_release: str = ""
    os_build: str = ""
    arch: str = ""  # platform.machine(): "AMD64", "ARM64", "x86_64"
    edition: str = ""  # Windows: "Professional", "Enterprise", "Core" (Home)…
    hostname_hash: str = ""  # makine adının sha256 kısaltması (raporda makine adı yazılmaz)


class Hello(ContractModel):
    token: str = Field(min_length=1)
    protocol_version: int
    schema_version: str
    tool_version: str
    # İstemcinin saati (`Clock.now()`, gönderilmeden hemen önce). Ajan sürücüsünün saatini buna eşitler:
    # sürücünün zaman damgaları motorun zaman tabanında olur (ADR 0040, karar 8). Yoksa eşitleme yapılmaz.
    clock: float | None = None


class Welcome(ContractModel):
    protocol_version: int
    schema_version: str
    tool_version: str
    platform: Platform
    capabilities: frozenset[Capability]
    agent: AgentInfo
    shared_dir: bool  # sunucu paylaşılan klasörle başlatıldı mı (istemci yolunu kendisi bilir)


class ConfigureParams(BaseModel):
    model_config = {"extra": "forbid"}
    config: dict[str, Any]
    master_seed: int
    run_id: str = Field(pattern=r"^[A-Za-z0-9._-]{1,128}$")
    # Yapı dosyası (file_id ya da paylaşılan klasöre göre yol). Sürücü yeteneklerinin bir kısmı onu ister
    # (Android: debuggable APK → depolama taraması); motor yetenekleri setup'tan önce okur.
    artifact: str | None = None


class Configured(ContractModel):
    platform: Platform
    capabilities: frozenset[Capability]


def check_versions(hello: Hello) -> None:
    """Protokol sürümü birebir aynı olmalı; şema sürümünde yalnızca ana sürüm aynı olmalı."""
    if hello.protocol_version != PROTOCOL_VERSION:
        raise RpcError(
            ErrorCode.VERSION_MISMATCH,
            f"protokol sürümü {hello.protocol_version}, ajan {PROTOCOL_VERSION} bekliyor",
            {"agent_protocol_version": PROTOCOL_VERSION},
        )
    from aegis.core.models import SCHEMA_VERSION

    if hello.schema_version.split(".", 1)[0] != SCHEMA_VERSION.split(".", 1)[0]:
        raise RpcError(
            ErrorCode.VERSION_MISMATCH,
            f"şema sürümü {hello.schema_version}, ajan {SCHEMA_VERSION}",
            {"agent_schema_version": SCHEMA_VERSION},
        )


# ---------------------------------------------------------------- dosyalar
class FileRef(ContractModel):
    """Sunucudaki bir dosya. `shared_path` paylaşılan klasöre göre göreli yoldur (varsa istemci oradan okur);
    yoksa istemci `file_read` ile `file_id`'den parça parça çeker."""

    file_id: str
    size: int = Field(ge=0)
    sha256: str
    shared_path: str | None = None


class FileChunk(ContractModel):
    data_b64: str
    eof: bool


# ---------------------------------------------------------------- yöntem tablosu
class NoParams(BaseModel):
    model_config = {"extra": "forbid"}


class SetupParams(BaseModel):
    """`setup`: yapı dosyası istemcinin makinesinde olabilir. `artifact` sunucuya önceden `file_write_*`
    ile gönderilmiş dosyanın kimliği ya da paylaşılan klasördeki göreli yoldur; `TargetSpec`'in geri kalanı
    aynen."""

    model_config = {"extra": "forbid"}
    artifact: str
    extra_artifacts: tuple[str, ...] = ()
    platform: Platform
    app_id: str | None = None
    launch_args: tuple[str, ...] = ()
    network: NetworkSpec | None = None


class ResetParams(BaseModel):
    model_config = {"extra": "forbid"}
    level: ResetLevel


class ScreenshotParams(BaseModel):
    """İstemcinin istediği dosya adı (yalnızca ad, klasör değil): sunucu kendi klasöründe üretir."""

    model_config = {"extra": "forbid"}
    name: str = Field(pattern=r"^[A-Za-z0-9._-]{1,128}$")


class ValuesParams(BaseModel):
    model_config = {"extra": "forbid"}
    values: tuple[str, ...]


class PerformParams(BaseModel):
    model_config = {"extra": "forbid"}
    action: Action


class FileReadParams(BaseModel):
    model_config = {"extra": "forbid"}
    file_id: str
    offset: int = Field(ge=0)
    length: int = Field(gt=0, le=FILE_CHUNK_BYTES)


class FileWriteBeginParams(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(pattern=r"^[A-Za-z0-9._-]{1,128}$")
    size: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    folder: bool = False  # (W11) içerik bir klasörün zip'i; ajan açar ve klasörü kullanır


class FileWriteChunkParams(BaseModel):
    model_config = {"extra": "forbid"}
    file_id: str
    data_b64: str


class FileIdParams(BaseModel):
    model_config = {"extra": "forbid"}
    file_id: str


@dataclass(frozen=True)
class Method:
    """Bir RPC yöntemi: parametre modeli, dönüş tipi ve `BaseDriver` karşılığı (yoksa protokolün kendi
    yöntemidir: el sıkışma, dosya aktarımı)."""

    name: str
    params: type[BaseModel]
    result: TypeAdapter[Any]
    driver_method: str | None


def _m(name: str, params: type[BaseModel], result: Any, driver: bool = True) -> Method:
    return Method(name, params, TypeAdapter(result), name if driver else None)


METHODS: Final[dict[str, Method]] = {
    m.name: m
    for m in (
        _m("hello", Hello, Welcome, driver=False),
        _m("configure", ConfigureParams, Configured, driver=False),
        # yaşam döngüsü
        _m("capabilities", NoParams, frozenset[Capability]),
        _m("preflight", NoParams, PreflightReport),
        _m("device_info", NoParams, DeviceInfo),
        _m("setup", SetupParams, AppInfo),
        _m("launch", NoParams, None),
        _m("reset_app_state", ResetParams, None),
        _m("teardown", NoParams, None),
        # gözlem
        _m("get_screen", NoParams, ScreenState),
        _m("capture_screenshot", ScreenshotParams, FileRef),
        _m("collect_telemetry", NoParams, TelemetrySnapshot),
        _m("drain_events", NoParams, list[DeviceEvent]),
        _m("watch_strings", ValuesParams, None),
        _m("drain_notices", NoParams, list[dict[str, Any]]),
        _m("drain_log_lines", NoParams, list[AppLogLine]),
        _m("scan_storage", ValuesParams, StorageScan),
        _m("entry_points", NoParams, EntryPoints),
        _m("reconnect", NoParams, bool),
        _m("release_network", NoParams, None),
        # eylem
        _m("perform", PerformParams, ActionResult),
        # dosya aktarımı (paylaşılan klasör yoksa)
        _m("file_read", FileReadParams, FileChunk, driver=False),
        _m("file_write_begin", FileWriteBeginParams, FileRef, driver=False),
        _m("file_write_chunk", FileWriteChunkParams, None, driver=False),
        _m("file_write_end", FileIdParams, FileRef, driver=False),
        _m("file_release", FileIdParams, None, driver=False),
    )
}

# `BaseDriver`'ın RPC'den geçmeyen yöntemleri: istemci kendi tarafında karşılar.
LOCAL_ONLY: Final = frozenset({"supports"})


def parse_params(method: str, params: Any) -> BaseModel:
    spec = METHODS.get(method)
    if spec is None:
        raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"bilinmeyen yöntem: {method}")
    try:
        return spec.params.model_validate(params if params is not None else {})
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False, include_input=False)[:5]
        raise RpcError(ErrorCode.INVALID_PARAMS, f"{method}: geçersiz parametre", {"errors": errors}) from exc


def dump_result(method: str, value: Any) -> Any:
    return METHODS[method].result.dump_python(value, mode="json")


def load_result(method: str, value: Any) -> Any:
    return METHODS[method].result.validate_python(value)
