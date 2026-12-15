"""A17 geniş tur: Android Yedekleme Hizmeti anahtarı gizli değer sayılmaz (cihazsız, APK'sız)."""

from __future__ import annotations

from typing import Any

from aegis.static.android_apk import _Resources


class FakeArsc:
    def get_packages_names(self) -> list[str]:
        return ["com.x"]

    def get_string_resources(self, package: str) -> bytes:
        return (
            b"<resources>"
            b'<string name="backup_api_key">AEdPqrEAAAAIabcdefghijklmnopqrstuvwxyzABCDE</string>'
            b'<string name="api_key">sk9f8e7d6c5b4a3210ZYXWVUTSRQPONM</string>'
            b"</resources>"
        )


class FakeApk:
    def get_android_resources(self) -> Any:
        return FakeArsc()


def test_backup_api_key_is_not_a_secret_source() -> None:
    elements = [s.element for s in _Resources(FakeApk()).secret_sources([])]
    assert elements == ["string api_key"]
