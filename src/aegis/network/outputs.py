"""`flows.jsonl` → `endpoint_map.json` + `openapi.json` + `sessions.json` — TDD-2 §5 "Koşu Dizini Düzeni".

Proxy süreci öldürülse de çalışır: girdi yalnızca diskteki kayıttır.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aegis.network.endpoint_map import EndpointMap, build_endpoint_map
from aegis.network.flow_model import FlowRecord, read_records
from aegis.network.schema_infer import build_openapi
from aegis.network.session_store import SessionStore


def write_network_outputs(
    network_dir: Path,
    title: str,
    sessions: SessionStore | None = None,
    skip_host: Callable[[str], bool] = lambda host: False,
) -> EndpointMap:
    """`skip_host`: hedef uygulamaya ait olmayan adresler (kayıtta kalır, haritaya girmez)."""
    records = [_as_served(r) for r in read_records(network_dir / "flows.jsonl") if not skip_host(r.host)]
    records = [r for r in records if r.mocked != "missing"]  # aracın ürettiği 404/502 API'yi anlatmaz
    records.sort(key=lambda r: r.flow_id)  # istek sırası
    endpoints = build_endpoint_map(records)
    _write(network_dir / "endpoint_map.json", endpoints.model_dump(mode="json"))
    _write(network_dir / "openapi.json", build_openapi(records, title))
    if sessions is not None:
        _write(network_dir / "sessions.json", {"credentials": sessions.masked()})
    return endpoints


def _as_served(record: FlowRecord) -> FlowRecord:
    """Aracın bozduğu yanıtta sunucunun özgün durumu esas alınır; süre kaosun gecikmesini içerir, sayılmaz."""
    if record.chaos is None:
        return record
    return record.model_copy(
        update={"status": record.chaos.original_status, "error": None, "ts_response": None}
    )


def _write(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
