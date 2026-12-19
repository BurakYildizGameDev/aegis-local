from aegis.drivers.windows.dbwin import parse_record


def test_parse_record_ansi_empty_and_truncated() -> None:
    assert parse_record((42).to_bytes(4, "little") + b"hello\0ignored") == (42, "hello")
    assert parse_record((7).to_bytes(4, "little")) == (7, "")
    assert parse_record(b"\x01\x02") == (0, "")
