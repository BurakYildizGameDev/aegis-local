"""JSON gövdelerinden şema çıkarımı ve OpenAPI 3.1 belgesi — TDD-1 §14.2, ADR 0007.

Şema her akış için proxy sürecinde çıkarılır (tam gövde yalnızca orada vardır; `flows.jsonl`'daki kesit 4 KB
ve maskelidir) ve değer içermez: yalnızca alan adları ve tipler. Birleştirme ana süreçte yapılır.
`genson` `network` ekstrasındadır; kurulu değilse şemalar boş kalır.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

from aegis.core.network import media_type
from aegis.network.endpoint_map import netloc, resolve_templates
from aegis.network.masking import parse_form, parse_json

if TYPE_CHECKING:
    from aegis.network.flow_model import FlowRecord

Schema = dict[str, Any]
MAX_SCHEMA_CHARS = 16 * 1024  # kimlikleri anahtar olarak kullanan dev nesneler: alanlara inilmez
_OPENAPI_METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})
_MISSING = frozenset({404, 405})
_PARAM = re.compile(r"\{(\w+)\}")


def infer_schema(data: Any) -> Schema:
    """Tek JSON değerinin şeması."""
    from genson import SchemaBuilder

    builder = SchemaBuilder(schema_uri=None)
    builder.add_object(data)
    schema: Schema = builder.to_schema()
    if len(json.dumps(schema)) > MAX_SCHEMA_CHARS:
        return {"type": "array" if isinstance(data, list) else "object"}
    return schema


def merge_schemas(schemas: Iterable[Schema]) -> Schema:
    """Aynı uç noktanın örnekleri: `required` her örnekte bulunan alanlardır, tip çakışması birleşir."""
    from genson import SchemaBuilder

    builder = SchemaBuilder(schema_uri=None)
    for schema in schemas:
        builder.add_schema(schema)
    merged: Schema = builder.to_schema()
    return merged


def infer_body_schema(body: bytes, content_type: str = "") -> Schema | None:
    if not body:
        return None
    form = parse_form(body, content_type)
    try:
        if form is not None:
            return infer_schema(dict(form))
        data = parse_json(body, content_type)
        return infer_schema(data) if data is not None else None
    except (ImportError, RecursionError):
        return None


# ---------------------------------------------------------------- OpenAPI
def build_openapi(records: Sequence[FlowRecord], title: str) -> dict[str, Any]:
    """Gözlenen trafiğin OpenAPI 3.1 belgesi. Aynı yol birden çok hostta görüldüyse tek işlemde birleşir;
    host ayrımı `servers` ve `endpoint_map.json`'dadır. Yalnızca 404/405 dönen yollar uç nokta değildir:
    haritada durur, belgeye girmez."""
    groups: dict[str, dict[str, list[FlowRecord]]] = defaultdict(lambda: defaultdict(list))
    hosts: dict[str, int] = defaultdict(int)
    for record, template in zip(records, resolve_templates(records), strict=True):
        hosts[_server(record)] += 1
        if template.startswith("/") and record.method.lower() in _OPENAPI_METHODS:
            groups[template][record.method.lower()].append(record)
    for template, methods in list(groups.items()):
        for method in [m for m, seen in methods.items() if {r.status for r in seen} <= _MISSING]:
            del methods[method]
        if not methods:
            del groups[template]
    servers = sorted(hosts, key=lambda h: (-hosts[h], h))
    paths: dict[str, Any] = {}
    for template in sorted(groups):
        unique, params = _unique_params(template)
        members = [r for rs in groups[template].values() for r in rs]
        item: dict[str, Any] = {}
        if params:
            item["parameters"] = [
                {"name": name, "in": "path", "required": True, "schema": _param_schema(kind)}
                for name, kind in params
            ]
        seen_on = {_server(r) for r in members}
        if seen_on != set(servers):
            item["servers"] = [{"url": url} for url in sorted(seen_on)]
        for method in sorted(groups[template]):
            item[method] = _operation(groups[template][method])
        paths[unique] = item
    return {
        "openapi": "3.1.0",
        "info": {
            "title": title,
            "version": "0",
            "description": "AegisLocal'ın gözlediği trafikten çıkarıldı. Yalnızca görülen istekleri kapsar.",
        },
        "servers": [{"url": url} for url in servers],
        "paths": paths,
    }


def _operation(records: list[FlowRecord]) -> dict[str, Any]:
    operation: dict[str, Any] = {"x-aegis-calls": len(records)}
    keys = sorted({k for r in records for k in r.query_keys})
    if keys:
        operation["parameters"] = [
            {
                "name": key,
                "in": "query",
                "required": all(key in r.query_keys for r in records),
                "schema": {"type": "string"},
            }
            for key in keys
        ]
    bodies = [r for r in records if r.req_body_size]
    if bodies:
        operation["requestBody"] = {
            "required": len(bodies) == len(records),
            "content": _content([(r.req_headers.get("content-type", ""), r.req_schema) for r in bodies]),
        }
    responses: dict[str, Any] = {}
    for status in sorted({r.status for r in records if r.status is not None}):
        same = [r for r in records if r.status == status]
        response: dict[str, Any] = {"description": f"gözlendi ({len(same)} kez)"}
        with_body = [r for r in same if r.resp_body_size]
        if with_body:
            response["content"] = _content([(r.content_type, r.resp_schema) for r in with_body])
        responses[str(status)] = response
    operation["responses"] = responses or {"default": {"description": "yanıt alınamadı"}}
    return operation


def _content(bodies: list[tuple[str, Schema | None]]) -> dict[str, Any]:
    by_type: dict[str, list[Schema]] = defaultdict(list)
    for content_type, schema in bodies:
        schemas = by_type[media_type(content_type) or "application/octet-stream"]
        if schema is not None:
            schemas.append(schema)
    return {
        media: {"schema": merge_schemas(schemas)} if schemas else {}
        for media, schemas in sorted(by_type.items())
    }


def _unique_params(template: str) -> tuple[str, list[tuple[str, str]]]:
    """OpenAPI aynı yolda yinelenen parametre adına izin vermez: `/a/{id}/b/{id}` → `{id}`, `{id2}`."""
    params: list[tuple[str, str]] = []
    counts: dict[str, int] = defaultdict(int)

    def rename(match: re.Match[str]) -> str:
        kind = match.group(1)
        counts[kind] += 1
        name = kind if counts[kind] == 1 else f"{kind}{counts[kind]}"
        params.append((name, kind))
        return f"{{{name}}}"

    return _PARAM.sub(rename, template), params


def _param_schema(kind: str) -> Schema:
    formats = {"uuid": "uuid", "email": "email"}
    if kind == "id":
        return {"type": "integer"}
    return {"type": "string", "format": formats[kind]} if kind in formats else {"type": "string"}


def _server(record: FlowRecord) -> str:
    default = 443 if record.scheme == "https" else 80
    address = netloc(record.host, record.port)
    return f"{record.scheme}://{address.rsplit(':', 1)[0] if record.port == default else address}"
