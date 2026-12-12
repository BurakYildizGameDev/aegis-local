"""ContentProvider denemesinin ölçülen sonucu neyi kanıtlıyor? — TDD-2 §9.3, ADR 0028.

Sürücü yalnızca ölçer (`achieved`: satır sayısı, sütun ADLARI, işaretin bulunup bulunmadığı; satır değerleri
hiçbir zaman olaya yazılmaz). Kararı bulgu için oracle, kalan vakaları atlamak için fuzzer aynı yerden alır.

- `data`: dışarıdan yapılan sorgu satır döndürdü,
- `sql`: `projection` değeri SQL'e aynen kondu: sorgu tablo yerine veritabanı şemasını döndürdü,
- `file`: `..%2F` içeren adresle uygulamanın klasörü dışındaki bir dosya okundu.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

ProviderChannel = Literal["data", "sql", "file"]
# sqlite_master tablosunun sütunları: `name` sıradan bir sütun adı olabilir, dördü birlikte olamaz.
SCHEMA_COLUMNS = frozenset({"type", "tbl_name", "rootpage", "sql"})


def provider_leak(params: Mapping[str, Any], achieved: Mapping[str, Any]) -> ProviderChannel | None:
    if params.get("op") == "read":
        return "file" if achieved.get("marker_found") else None
    if not achieved.get("rows"):
        return None
    if params.get("probe") == "sql" and set(achieved.get("columns") or ()) >= SCHEMA_COLUMNS:
        return "sql"
    return "data"
