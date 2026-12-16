"""Koşu dizini — TDD-2 §5 "Koşu Dizini Düzeni".

    reports/<app_id>_<YYYYMMDDTHHMMSS>/
        run.json  events.jsonl  findings.json  device_state_guard.json
        windows_state_guard.json  aegis.log  screen_graph.json
        evidence/  static/  network/  report.json  report.html  report.sarif  junit.xml  suppressions.json

Duvar saati (`now`) yalnızca dizin adı için, çağıran tarafından (CLI) verilir; motor saatine
(ADR 0004) karışmaz.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from aegis.core.events import POST_RUN_KINDS

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class RunDir:
    root: Path

    @property
    def run_id(self) -> str:
        return self.root.name

    @property
    def manifest_path(self) -> Path:
        return self.root / "run.json"

    @property
    def events_path(self) -> Path:
        return self.root / "events.jsonl"

    @property
    def findings_path(self) -> Path:
        return self.root / "findings.json"

    @property
    def guard_path(self) -> Path:
        return self.root / "device_state_guard.json"

    @property
    def windows_guard_path(self) -> Path:
        return self.root / "windows_state_guard.json"

    @property
    def log_path(self) -> Path:
        return self.root / "aegis.log"

    @property
    def evidence_dir(self) -> Path:
        return self.root / "evidence"

    @property
    def static_dir(self) -> Path:
        return self.root / "static"

    @property
    def network_dir(self) -> Path:
        return self.root / "network"

    @property
    def screen_graph_path(self) -> Path:
        return self.root / "screen_graph.json"

    @property
    def scratch_dir(self) -> Path:
        """Geçici dosyalar (ör. algısal hash için son ekran görüntüsü); rapora girmez."""
        return self.root / "tmp"

    @property
    def report_json_path(self) -> Path:
        return self.root / "report.json"

    @property
    def report_html_path(self) -> Path:
        return self.root / "report.html"

    @property
    def report_sarif_path(self) -> Path:
        return self.root / "report.sarif"

    @property
    def suppressions_path(self) -> Path:
        """Koşuda geçerli olan bastırma kuralları (ADR 0035)."""
        return self.root / "suppressions.json"

    @property
    def junit_path(self) -> Path:
        return self.root / "junit.xml"

    def write_manifest(self, data: Mapping[str, Any]) -> None:
        """`run.json`'u atomik yazar (geçici dosya + yer değiştirme)."""
        tmp = self.manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
        os.replace(tmp, self.manifest_path)

    def update_manifest(self, data: Mapping[str, Any]) -> None:
        """`run.json`'a alan ekler; dosya yoksa ya da bozuksa dokunmaz (sonuç bundan etkilenmesin)."""
        try:
            current = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.write_manifest({**current, **data})

    def is_finished(self) -> bool:
        """`events.jsonl`'ın son tam satırı `run_finished` ise ve guard geri yüklenmişse True."""
        if self.guard_path.is_file():
            try:
                guard = json.loads(self.guard_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return False
            if isinstance(guard, dict) and guard.get("restored") is False:
                return False
        if self.windows_guard_path.is_file():
            try:
                guard = json.loads(self.windows_guard_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return False
            if isinstance(guard, dict) and guard.get("restored") is False:
                return False
        return _last_event_kind(self.events_path) == "run_finished"  # koşu sonrası ekler atlanır


def safe_app_id(app_id: str) -> str:
    cleaned = _SAFE.sub("_", app_id).strip("._")
    return cleaned or "app"


def create_run_dir(base: Path, app_id: str, now: datetime) -> RunDir:
    """`<base>/<app_id>_<YYYYMMDDTHHMMSS>` oluşturur; aynı ad varsa `_2`, `_3`... eklenir."""
    base.mkdir(parents=True, exist_ok=True)
    stem = f"{safe_app_id(app_id)}_{now.strftime('%Y%m%dT%H%M%S')}"
    candidate = base / stem
    suffix = 2
    while True:
        try:
            candidate.mkdir()
            break
        except FileExistsError:
            candidate = base / f"{stem}_{suffix}"
            suffix += 1
    run_dir = RunDir(candidate)
    run_dir.evidence_dir.mkdir()
    return run_dir


def find_unfinished_runs(base: Path) -> list[RunDir]:
    """Temizlenmeden kapanmış koşular: olay günlüğü `run_finished` ile bitmemiş ya da guard geri yüklenmemiş.

    Bir sonraki `aegis run` başlangıcında uyarı için kullanılır (`aegis doctor --restore <dir>`).
    """
    if not base.is_dir():
        return []
    runs = [RunDir(p) for p in sorted(base.iterdir()) if p.is_dir() and (p / "events.jsonl").is_file()]
    return [r for r in runs if not r.is_finished()]


def _last_event_kind(path: Path) -> str | None:
    if not path.is_file():
        return None
    with path.open("rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - 65536))
        tail = fh.read()
    for line in reversed(tail.splitlines()):
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue  # yarım son satır
        kind = obj.get("kind") if isinstance(obj, dict) else None
        if kind in POST_RUN_KINDS:
            continue  # `aegis minimize` ekleri (ADR 0024): bitmişliği değiştirmez
        return kind
    return None
