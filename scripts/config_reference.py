"""Yapılandırma referansını (`docs/kullanim/ayarlar.md`) `RunConfig` modelinden üretir.

    uv run python scripts/config_reference.py [--check]

Açıklama, alanın yanındaki ya da hemen üstündeki yorumdur (`core/config.py`); yoksa
`config/default_profile.yaml`'daki yorum kullanılır. Hiçbiri yoksa hata verir: yeni ayar açıklamasız kalmasın.
"""

from __future__ import annotations

import argparse
import ast
import inspect
import json
import re
import sys
import types
import typing
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pydantic_core import PydanticUndefined

from aegis.core import config as module
from aegis.core.config import RunConfig

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "kullanim" / "ayarlar.md"
PROFILE = ROOT / "config" / "default_profile.yaml"
# Aşama numaraları ve belge göndermeleri kullanıcıya bir şey söylemez.
_NOISE = re.compile(r"\((?:A\d+|TDD|ADR)[^)]*\)|\bA\d+ \(ADR \d+\):|; ADR \d+")
SKIPPED = {"schema_version", "setup_flows"}
HEADER = """# Ayarlar

<!-- Üretilir: uv run python scripts/config_reference.py — elle düzenlemeyin. -->

Değerler şu sırayla birleşir, sonraki öncekini ezer: varsayılanlar → `config/profiles/<mode>.yaml` →
`--config` dosyası → ortam değişkenleri → komut satırı.

- **YAML:** `--config ayarlar.yaml` dosyasında yalnızca değiştirmek istediğiniz anahtarları yazın.
- **Ortam değişkeni:** `AEGIS_` + bölüm ve anahtar, büyük harfle, `__` ile ayrılmış. Örnek: `network.port` →
  `AEGIS_NETWORK__PORT=9090`.
- Bilinmeyen anahtar ya da geçersiz değer koşuyu başlatmaz (çıkış kodu 3).
- `quick` ve `aggressive` modları bazı varsayılanları değiştirir. Koşuda geçerli olan değerler
  `run.json`'dadır.

Giriş adımları (`setup_flows`) için: [Giriş gerektiren uygulamalar](04-giris-gerektiren-uygulamalar.md).
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="yazma; güncel değilse 1 ile çık")
    check = parser.parse_args().check
    text, missing = render()
    if missing:
        print("açıklaması olmayan ayarlar (core/config.py'ye yorum ekleyin):", *missing, sep="\n  ")
        return 1
    current = OUT.read_text(encoding="utf-8") if OUT.is_file() else ""
    if check:
        if current != text:
            print("ayarlar.md güncel değil → uv run python scripts/config_reference.py")
            return 1
        print("ayarlar.md güncel")
        return 0
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"yazıldı: {OUT}")
    return 0


def render() -> tuple[str, list[str]]:
    yaml_notes = _profile_comments(PROFILE.read_text(encoding="utf-8"))
    parts = [HEADER]
    missing: list[str] = []
    for name, field in RunConfig.model_fields.items():
        if name in SKIPPED:
            continue
        rows = list(_rows(field.annotation, name, yaml_notes))
        missing += [path for path, _, _, note in rows if not note]
        parts.append(f"\n## {name}\n\n| Ayar | Varsayılan | Değerler | Açıklama |\n|---|---|---|---|\n")
        parts += [f"| `{p}` | {d} | {v} | {_cell(n)} |\n" for p, d, v, n in rows]
    return "".join(parts), missing


def _rows(model: Any, prefix: str, yaml_notes: dict[str, str]) -> typing.Iterator[tuple[str, str, str, str]]:
    notes = _class_comments(model)
    for name, field in model.model_fields.items():
        path = f"{prefix}.{name}"
        kind = field.annotation
        if isinstance(kind, type) and issubclass(kind, BaseModel):
            yield from _rows(kind, path, yaml_notes)
            continue
        default = field.get_default(call_default_factory=True)
        note = notes.get(name) or yaml_notes.get(path, "")
        yield path, _default(default), _values(kind, field.metadata), _NOISE.sub("", note).strip(" ;.")


def _class_comments(model: type[BaseModel]) -> dict[str, str]:
    """alan → satır sonu yorumu ya da hemen üstündeki yorum satırları"""
    lines = inspect.getsource(model).splitlines()
    tree = ast.parse("\n".join(line for line in lines))
    body = typing.cast(ast.ClassDef, tree.body[0]).body
    notes = {}
    for node in body:
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
            continue
        trailing = ""
        for line in lines[node.lineno - 1 : node.end_lineno]:
            trailing = trailing or line.partition("  # ")[2]
        above = []
        index = node.lineno - 2
        while index >= 0 and lines[index].strip().startswith("# "):
            above.insert(0, lines[index].strip()[2:])
            index -= 1
        notes[node.target.id] = " ".join(filter(None, [" ".join(above), trailing.strip()]))
    return notes


def _profile_comments(text: str) -> dict[str, str]:
    notes: dict[str, str] = {}
    stack: list[tuple[int, str]] = []
    for line in text.splitlines():
        match = re.match(r"( *)([a-z_0-9]+):(.*)", line)
        if match is None:
            continue
        indent = len(match[1])
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, match[2]))
        comment = re.search(r"(?:^|\s)# (.+)$", match[3])
        if comment:
            notes[".".join(key for _, key in stack)] = comment[1]
    return notes


def _default(value: Any) -> str:
    if value is PydanticUndefined:
        return "zorunlu"
    if value is None:
        return "yok"
    if isinstance(value, Enum):
        value = value.value
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if text == "":
        return "boş"
    return "`" + (text if len(text) <= 60 else text[:57] + "…").replace("|", "\\|") + "`"


def _values(kind: Any, metadata: list[Any]) -> str:
    return f"{_type(kind)}{_range(metadata)}"


def _type(kind: Any) -> str:
    origin = typing.get_origin(kind)
    if origin is typing.Annotated:
        base, *rest = typing.get_args(kind)
        return f"{_type(base)}{_range(rest)}"
    if origin is typing.Literal:
        return ", ".join(f"`{v}`" for v in typing.get_args(kind))
    if origin in {typing.Union, types.UnionType}:
        return " ya da ".join(_type(a) for a in typing.get_args(kind) if a is not type(None))
    if origin in {list, tuple}:
        inner = [a for a in typing.get_args(kind) if a is not Ellipsis]
        if origin is tuple and len(inner) == 2 and Ellipsis not in typing.get_args(kind):
            return "[en az, en çok]"
        return f"liste ({_type(inner[0])})"
    if origin is dict:
        return "eşleme"
    if isinstance(kind, type) and issubclass(kind, Enum):
        return ", ".join(f"`{v.value}`" for v in kind)
    return {bool: "`true`, `false`", int: "tamsayı", float: "sayı", str: "metin"}[kind]


def _range(metadata: list[Any]) -> str:
    bounds = []
    for item in metadata:
        for part in getattr(item, "metadata", [item]):
            for attribute, sign in (("gt", ">"), ("ge", "≥"), ("lt", "<"), ("le", "≤")):
                if (value := getattr(part, attribute, None)) is not None:
                    bounds.append(f"{sign} {value:g}")
    return f" ({', '.join(bounds)})" if bounds else ""


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("|", "\\|")


if __name__ == "__main__":
    assert module.__file__
    sys.exit(main())
