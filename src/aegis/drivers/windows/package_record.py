"""Koşunun kurduğu paketin kaydı (W11, ADR 0049). Kurulumdan önce yazılır: araç zorla kapatılsa da
`aegis doctor --restore` paketi bulup kaldırabilir."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class PackageRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    kind: Literal["msi", "msix"]
    # Dosya elle değiştirilmiş olabilir; değer msiexec komut satırına girer.
    id: str = Field(pattern=r"^(\{[0-9A-Fa-f-]{36}\}|[A-Za-z0-9.-]{3,50})$")  # ürün kodu ya da paket adı
    full_name: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._~-]+$")  # MSIX, kurulumdan sonra
    artifact: str
    restored: bool = False

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(self.model_dump_json(indent=2) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)


def pending_package(path: Path) -> bool:
    """Kaydı açık (kaldırıldığı doğrulanmamış) paket var mı? Okunamayan kayıt açık sayılır."""
    if not path.is_file():
        return False
    try:
        return not PackageRecord.model_validate_json(path.read_text(encoding="utf-8")).restored
    except (OSError, UnicodeDecodeError, ValidationError):
        return True
