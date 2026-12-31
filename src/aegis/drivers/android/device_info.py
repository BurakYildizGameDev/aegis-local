"""Cihaz bilgisi: `getprop` + `wm size` ayrıştırma (saf fonksiyonlar fixture'larla test edilir)."""

from __future__ import annotations

import re

from aegis.core.models import DeviceInfo, Platform
from aegis.drivers.android.adb import AdbClient

_PROP = re.compile(r"^\[(?P<key>[^\]]+)\]: \[(?P<value>.*)\]$")
_WM_SIZE = re.compile(r"(?:Override|Physical) size: (?P<w>\d+)x(?P<h>\d+)")
_WM_DENSITY = re.compile(r"(?P<kind>Override|Physical) density: (?P<dpi>\d+)")


def parse_getprop(text: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for line in text.splitlines():
        match = _PROP.match(line.strip())
        if match:
            props[match["key"]] = match["value"]
    return props


def parse_wm_size(text: str) -> tuple[int, int] | None:
    """`wm size`: Override varsa o geçerlidir (Physical'dan sonra yazılır)."""
    sizes = {m.group(0).split()[0]: (int(m["w"]), int(m["h"])) for m in _WM_SIZE.finditer(text)}
    return sizes.get("Override") or sizes.get("Physical")


def parse_wm_density(text: str) -> int | None:
    """`wm density`: geçersiz kılma varsa onu, yoksa fiziksel yoğunluğu döndürür."""
    densities = {m["kind"]: int(m["dpi"]) for m in _WM_DENSITY.finditer(text)}
    return densities.get("Override") or densities.get("Physical")


def device_info_from(
    serial: str, props: dict[str, str], size: tuple[int, int] | None, density_dpi: int | None = None
) -> DeviceInfo:
    sdk = props.get("ro.build.version.sdk", "")
    width, height = size or (0, 0)
    is_emulator = (
        serial.startswith("emulator-")
        or props.get("ro.kernel.qemu") == "1"
        or (props.get("ro.boot.qemu") == "1")
    )
    rooted = props.get("ro.debuggable") == "1" and props.get("ro.build.type") in {"userdebug", "eng"}
    return DeviceInfo(
        platform=Platform.ANDROID,
        device_id=serial,
        os_version=props.get("ro.build.version.release", ""),
        api_level=int(sdk) if sdk.isdigit() else None,
        model=props.get("ro.product.model", ""),
        abi=props.get("ro.product.cpu.abi", ""),
        screen_width=width,
        screen_height=height,
        density_dpi=density_dpi,
        is_emulator=is_emulator,
        is_rooted=rooted,
    )


def read_device_info(adb: AdbClient) -> DeviceInfo:
    props = parse_getprop(adb.query("getprop").stdout)
    size = parse_wm_size(adb.query("wm", "size", check=False).stdout)
    density = parse_wm_density(adb.query("wm", "density", check=False).stdout)
    return device_info_from(adb.serial or "", props, size, density)
