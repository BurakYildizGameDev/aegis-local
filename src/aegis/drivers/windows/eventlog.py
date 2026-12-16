"""Windows Event Log XML ayrıştırıcısı (Application kanalı: 1000, 1026, 1002)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

_XML_DECL = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)
_DOTNET_APP = re.compile(r"^\s*Application:\s*(?P<app>.+?)\s*$", re.MULTILINE)
_DOTNET_EXC = re.compile(r"^\s*Exception Info:\s*(?P<exc>[A-Za-z_][\w.`+]*)", re.MULTILINE)


@dataclass(frozen=True)
class WinEvent:
    record_id: int
    event_id: int
    provider: str
    time: str
    app_name: str = ""
    app_path: str = ""
    module: str = ""
    offset: str = ""
    exception_code: str = ""
    pid: int | None = None
    text: str = ""


def extract_dotnet_exception(text: str) -> str | None:
    """`.NET Runtime` EventID 1026 metninden istisna sınıf adını çıkarır."""
    match = _DOTNET_EXC.search(text)
    return match.group("exc") if match else None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_by_local(parent: ET.Element, name: str) -> ET.Element | None:
    for child in parent:
        if _local(child.tag) == name:
            return child
    return None


def _parse_int(value: str | None, *, base: int = 10) -> int | None:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        if raw.lower().startswith("0x"):
            return int(raw, 16)
        return int(raw, base)
    except ValueError:
        return None


def _normalize_hex(value: str) -> str:
    raw = value.strip()
    if not raw:
        return ""
    parsed = _parse_int(raw, base=16)
    return f"0x{parsed & 0xFFFFFFFF:08X}" if parsed is not None else raw


def _event_data_fields(event_data: ET.Element) -> tuple[dict[str, str], list[str]]:
    named: dict[str, str] = {}
    positional: list[str] = []
    for child in event_data:
        if _local(child.tag) != "Data":
            continue
        text = (child.text or "").strip()
        positional.append(text)
        name = child.attrib.get("Name")
        if name:
            named[name] = text
    return named, positional


def _parse_1000(
    record_id: int, provider: str, time_str: str, event_data: ET.Element | None
) -> WinEvent | None:
    if event_data is None:
        return None  # ör. Microsoft-Windows-LoadPerf (<UserData>)
    if provider and provider != "Application Error":
        return None
    named, pos = _event_data_fields(event_data)
    app_name = named.get("AppName") or (pos[0] if len(pos) > 0 else "")
    module = named.get("ModuleName") or (pos[3] if len(pos) > 3 else "")
    exc_raw = named.get("ExceptionCode") or (pos[6] if len(pos) > 6 else "")
    offset = named.get("FaultingOffset") or (pos[7] if len(pos) > 7 else "")
    pid_raw = named.get("ProcessId") or (pos[8] if len(pos) > 8 else "")
    app_path = named.get("AppPath") or (pos[10] if len(pos) > 10 else "")
    exception_code = _normalize_hex(exc_raw)
    pid = _parse_int(pid_raw, base=16)
    loc = f"{module}+{offset}" if module and offset else module
    summary = f"{loc} ({exception_code})".strip() if loc or exception_code else ""
    return WinEvent(
        record_id=record_id,
        event_id=1000,
        provider=provider,
        time=time_str,
        app_name=app_name,
        app_path=app_path,
        module=module,
        offset=offset,
        exception_code=exception_code,
        pid=pid,
        text=summary,
    )


def _parse_1026(
    record_id: int, provider: str, time_str: str, exec_pid: int | None, event_data: ET.Element | None
) -> WinEvent | None:
    if event_data is None:
        return None
    chunks = [
        (child.text or "").strip() for child in event_data if _local(child.tag) == "Data" and child.text
    ]
    text = "\n".join(chunks).strip()
    app_match = _DOTNET_APP.search(text)
    app_name = app_match.group("app").strip() if app_match else ""
    return WinEvent(
        record_id=record_id,
        event_id=1026,
        provider=provider,
        time=time_str,
        app_name=app_name,
        pid=exec_pid if exec_pid and exec_pid > 0 else None,
        text=text,
    )


def _parse_1002(
    record_id: int, provider: str, time_str: str, event_data: ET.Element | None
) -> WinEvent | None:
    if event_data is None:
        return None
    named, pos = _event_data_fields(event_data)
    app_name = named.get("AppName") or (pos[0] if len(pos) > 0 else "")
    pid_raw = named.get("ProcessId") or (pos[2] if len(pos) > 2 else "")
    app_path = named.get("AppPath") or (pos[5] if len(pos) > 5 else "")
    text = " | ".join(p for p in pos if p)
    return WinEvent(
        record_id=record_id,
        event_id=1002,
        provider=provider,
        time=time_str,
        app_name=app_name,
        app_path=app_path,
        pid=_parse_int(pid_raw, base=16),
        text=text,
    )


def parse_events(xml: str) -> list[WinEvent]:
    """`wevtutil qe Application /f:xml` çıktısından 1000/1026/1002 kayıtlarını ayrıştırır."""
    cleaned = _XML_DECL.sub("", xml.lstrip("\ufeff \t\r\n")).strip()
    if not cleaned:
        return []
    try:
        root = ET.fromstring(f"<Events>{cleaned}</Events>")
    except ET.ParseError:
        return []

    parsed: list[WinEvent] = []
    for elem in root:
        if _local(elem.tag) != "Event":
            continue
        system = _child_by_local(elem, "System")
        if system is None:
            continue
        rec_node = _child_by_local(system, "EventRecordID")
        id_node = _child_by_local(system, "EventID")
        prov_node = _child_by_local(system, "Provider")
        time_node = _child_by_local(system, "TimeCreated")
        exec_node = _child_by_local(system, "Execution")
        record_id = _parse_int(rec_node.text if rec_node is not None else None)
        event_id = _parse_int(id_node.text if id_node is not None else None)
        if record_id is None or event_id is None:
            continue
        provider = prov_node.attrib.get("Name", "") if prov_node is not None else ""
        time_str = time_node.attrib.get("SystemTime", "") if time_node is not None else ""
        exec_pid = _parse_int(exec_node.attrib.get("ProcessID") if exec_node is not None else None)
        event_data = _child_by_local(elem, "EventData")

        item: WinEvent | None = None
        if event_id == 1000:
            item = _parse_1000(record_id, provider, time_str, event_data)
        elif event_id == 1026:
            item = _parse_1026(record_id, provider, time_str, exec_pid, event_data)
        elif event_id == 1002:
            item = _parse_1002(record_id, provider, time_str, event_data)
        if item is not None:
            parsed.append(item)
    return parsed
