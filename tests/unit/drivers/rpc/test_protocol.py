"""Sürücü RPC protokolünün birim testleri (src/aegis/drivers/rpc/protocol.py, ADR 0040)."""

from __future__ import annotations

import inspect
import json
from typing import Any

import pytest

from aegis.core.errors import (
    AppNotRunning,
    DeviceUnavailable,
    DriverError,
    DriverTimeout,
    InstallFailed,
    NotLaunchable,
    PreflightFailed,
)
from aegis.core.models import SCHEMA_VERSION, Capability
from aegis.drivers.base import BaseDriver
from aegis.drivers.rpc.protocol import (
    FILE_CHUNK_BYTES,
    HEADER,
    LOCAL_ONLY,
    METHODS,
    PROTOCOL_VERSION,
    ErrorCode,
    Hello,
    RpcError,
    ScreenshotParams,
    check_versions,
    decode_body,
    dump_result,
    encode_frame,
    error_for,
    exception_for,
    frame_length,
    load_result,
    parse_params,
    request,
)


def test_frame_roundtrip_with_turkish_text() -> None:
    """Türkçe karakterli JSON-RPC iletisi çerçeveleme gidiş-dönüşünde korunur."""
    msg = request(1, "watch_strings", {"values": ["şğüöçıİĞÜŞÖÇ"]})
    frame = encode_frame(msg)
    header_size = HEADER.size
    length = frame_length(frame[:header_size])
    body = frame[header_size : header_size + length]
    assert len(body) == length
    assert decode_body(body) == msg


def test_encode_frame_rejects_oversized_message() -> None:
    """Sınırı aşan ileti encode_frame tarafından reddedilir."""
    oversized = request(1, "watch_strings", {"values": ["x" * 64]})
    with pytest.raises(RpcError) as exc_info:
        encode_frame(oversized, max_bytes=32)
    assert exc_info.value.code == ErrorCode.MESSAGE_TOO_LARGE


def test_frame_length_rejects_oversized_header_without_body() -> None:
    """Sınırı aşan başlık gövde okunmadan MESSAGE_TOO_LARGE ile reddedilir."""
    header = HEADER.pack(65)
    with pytest.raises(RpcError) as exc_info:
        frame_length(header, max_bytes=64)
    assert exc_info.value.code == ErrorCode.MESSAGE_TOO_LARGE


@pytest.mark.parametrize("raw", [b"\xff\xfe", b"{gecersiz"])
def test_decode_body_parse_error(raw: bytes) -> None:
    """Geçersiz UTF-8 ve geçersiz JSON PARSE_ERROR verir."""
    with pytest.raises(RpcError) as exc_info:
        decode_body(raw)
    assert exc_info.value.code == ErrorCode.PARSE_ERROR


@pytest.mark.parametrize("raw", [b'{"jsonrpc":"1.0","id":1}', b"[1,2,3]"])
def test_decode_body_invalid_request(raw: bytes) -> None:
    """JSON-RPC 2.0 olmayan veya liste olan gövde INVALID_REQUEST verir."""
    with pytest.raises(RpcError) as exc_info:
        decode_body(raw)
    assert exc_info.value.code == ErrorCode.INVALID_REQUEST


@pytest.mark.parametrize(
    "exc_cls",
    [DeviceUnavailable, DriverTimeout, AppNotRunning, NotLaunchable, PreflightFailed, DriverError],
)
def test_driver_exception_roundtrip_preserves_exact_type(exc_cls: type[Exception]) -> None:
    """Sürücü istisnaları alt sınıf sırası korunarak aynı türde geri döner."""
    exc = exc_cls("hata mesajı")
    code, data = error_for(exc)
    restored = exception_for(int(code), str(exc), data)
    assert type(restored) is exc_cls
    assert str(restored) == "hata mesajı"


def test_install_failed_roundtrip_preserves_install_code() -> None:
    """InstallFailed içindeki INSTALL_FAILED_* kodu gidiş-dönüşte korunur."""
    exc = InstallFailed("x", "INSTALL_FAILED_OLDER_SDK")
    code, data = error_for(exc)
    restored = exception_for(int(code), str(exc), data)
    assert type(restored) is InstallFailed
    assert restored.code == "INSTALL_FAILED_OLDER_SDK"
    assert str(restored) == "x"


def test_unknown_exception_maps_to_internal_error() -> None:
    """Tanınmayan istisna tür adını koruyarak INTERNAL_ERROR üretir."""
    code, data = error_for(ValueError("beklenmeyen"))
    assert code == ErrorCode.INTERNAL_ERROR
    assert data == {"type": "ValueError"}


def test_rpc_error_preserves_own_code() -> None:
    """RpcError error_for çağrısında kendi kodunu ve verisini korur."""
    rpc_err = RpcError(ErrorCode.BUSY, "meşgul", {"istemci": 2})
    code, data = error_for(rpc_err)
    assert code == ErrorCode.BUSY
    assert data == {"istemci": 2}


def test_unknown_numeric_code_falls_back_to_internal_error() -> None:
    """Bilinmeyen sayısal kod INTERNAL_ERROR'a düşer ve özgün kodu data içinde saklar."""
    unknown = exception_for(-32099, "tanımsız", {"ek": "bilgi"})
    assert isinstance(unknown, RpcError)
    assert unknown.code == ErrorCode.INTERNAL_ERROR
    assert unknown.data["code"] == -32099


def test_methods_cover_all_public_base_driver_methods() -> None:
    """METHODS tablosu LOCAL_ONLY dışındaki tüm BaseDriver public yöntemlerini kapsar."""
    public_methods = {
        name
        for name, _ in inspect.getmembers(BaseDriver, predicate=inspect.isfunction)
        if not name.startswith("_")
    }
    expected = public_methods - LOCAL_ONLY
    mapped = {spec.driver_method for spec in METHODS.values() if spec.driver_method is not None}
    assert expected <= set(METHODS)
    assert mapped == expected
    assert LOCAL_ONLY.isdisjoint(METHODS)


def test_protocol_only_methods_have_none_driver_method() -> None:
    """driver_method değeri None olanlar protokol yöntemleridir."""
    protocol_only = {name for name, spec in METHODS.items() if spec.driver_method is None}
    assert "hello" in protocol_only
    assert "configure" in protocol_only
    assert any(name.startswith("file_") for name in protocol_only)
    assert all(name in {"hello", "configure"} or name.startswith("file_") for name in protocol_only)


def test_check_versions_accepts_matching_and_minor_schema() -> None:
    """Eşleşen sürümler ve aynı ana şema sürümü ('1.7') kabul edilir."""
    major = SCHEMA_VERSION.split(".", 1)[0]
    check_versions(
        Hello(
            token="t",
            protocol_version=PROTOCOL_VERSION,
            schema_version=SCHEMA_VERSION,
            tool_version="0.1.0",
        )
    )
    check_versions(
        Hello(
            token="t",
            protocol_version=PROTOCOL_VERSION,
            schema_version=f"{major}.7",
            tool_version="0.1.0",
        )
    )


def test_check_versions_rejects_protocol_and_major_schema_mismatch() -> None:
    """Farklı protokol veya ana şema sürümü ('2.0') VERSION_MISMATCH fırlatır."""
    next_major = str(int(SCHEMA_VERSION.split(".", 1)[0]) + 1)
    bad_proto = Hello(
        token="t",
        protocol_version=PROTOCOL_VERSION + 1,
        schema_version=SCHEMA_VERSION,
        tool_version="0.1.0",
    )
    with pytest.raises(RpcError) as proto_exc:
        check_versions(bad_proto)
    assert proto_exc.value.code == ErrorCode.VERSION_MISMATCH

    bad_schema = Hello(
        token="t",
        protocol_version=PROTOCOL_VERSION,
        schema_version=f"{next_major}.0",
        tool_version="0.1.0",
    )
    with pytest.raises(RpcError) as schema_exc:
        check_versions(bad_schema)
    assert schema_exc.value.code == ErrorCode.VERSION_MISMATCH


def test_parse_params_unknown_method() -> None:
    """Bilinmeyen yöntem METHOD_NOT_FOUND fırlatır."""
    with pytest.raises(RpcError) as exc_info:
        parse_params("bilinmeyen_yontem", {})
    assert exc_info.value.code == ErrorCode.METHOD_NOT_FOUND


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("launch", {"fazla": 1}),
        ("reset_app_state", {"level": 12345}),
    ],
)
def test_parse_params_invalid_params_serializable_errors(method: str, params: dict[str, Any]) -> None:
    """Fazla alan veya yanlış tip INVALID_PARAMS ve JSON serileştirilebilir hata listesi verir."""
    with pytest.raises(RpcError) as exc_info:
        parse_params(method, params)
    assert exc_info.value.code == ErrorCode.INVALID_PARAMS
    errors = exc_info.value.data["errors"]
    assert isinstance(errors, list)
    assert len(errors) > 0
    assert json.dumps(errors)


@pytest.mark.parametrize("bad_name", ["../x.png", "a/b.png"])
def test_parse_params_screenshot_rejects_path_traversal(bad_name: str) -> None:
    """ScreenshotParams klasör ayırıcı veya üst dizin içeren adları reddeder."""
    with pytest.raises(RpcError) as exc_info:
        parse_params("capture_screenshot", {"name": bad_name})
    assert exc_info.value.code == ErrorCode.INVALID_PARAMS


def test_parse_params_screenshot_accepts_valid_name() -> None:
    """ScreenshotParams geçerli dosya adını kabul eder."""
    parsed = parse_params("capture_screenshot", {"name": "shot_1.png"})
    assert isinstance(parsed, ScreenshotParams)
    assert parsed.name == "shot_1.png"


def test_parse_params_file_read_rejects_oversized_length() -> None:
    """FileReadParams FILE_CHUNK_BYTES sınırını aşan uzunluğu reddeder."""
    with pytest.raises(RpcError) as exc_info:
        parse_params("file_read", {"file_id": "f1", "offset": 0, "length": FILE_CHUNK_BYTES + 1})
    assert exc_info.value.code == ErrorCode.INVALID_PARAMS


@pytest.mark.parametrize("bad_sha", ["A" * 64, "a" * 63])
def test_parse_params_file_write_begin_rejects_invalid_sha256(bad_sha: str) -> None:
    """FileWriteBeginParams büyük harfli veya 63 haneli sha256 değerini reddeder."""
    with pytest.raises(RpcError) as exc_info:
        parse_params("file_write_begin", {"name": "app.apk", "size": 10, "sha256": bad_sha})
    assert exc_info.value.code == ErrorCode.INVALID_PARAMS


@pytest.mark.parametrize(
    ("method", "value"),
    [
        ("capabilities", frozenset({Capability.TAP, Capability.UI_TREE, Capability.SCREENSHOT})),
        ("drain_events", []),
        ("reconnect", True),
        ("launch", None),
    ],
)
def test_result_roundtrip(method: str, value: Any) -> None:
    """dump_result ve load_result gidiş-dönüşte sonucu korur."""
    wire = json.loads(json.dumps(dump_result(method, value)))
    assert load_result(method, wire) == value
