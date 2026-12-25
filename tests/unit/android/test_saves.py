"""Süreç öldürülünce bozulan kayıt dosyası (STAB-SAVE-001, ADR 0060)."""

from __future__ import annotations

import gzip
import io
import json
import tarfile
from typing import Any

import pytest

from aegis.core.errors import DriverTimeout
from aegis.core.events import RunEvent
from aegis.core.findings import Confidence
from aegis.core.models import ActionType
from aegis.drivers.android.adb import CompletedCommand
from aegis.drivers.android.saves import SaveWatch, kind_of
from aegis.oracles.save_file import SaveFileOracle

from ..oracles.test_a6_oracles import RecentCtx
from .fakes import FakeAdb, done
from .test_input import action, screen
from .test_stress_input import kill, make_world

PKG = "com.aegis.target"
GOOD = json.dumps({"level": list(range(40))}).encode()
SAVE = "files/save.json"


class _Phone(FakeAdb):
    def __init__(self, files: dict[str, bytes]) -> None:
        super().__init__()
        self.files = files
        self.broken = False
        self.shell_handler = self._files

    def _files(self, argv: list[str]) -> CompletedCommand | None:
        if "find" not in argv:
            return None
        if self.broken:
            raise DriverTimeout("adb")
        return done("".join(f"{len(d)} {i} {p}\n" for i, (p, d) in enumerate(self.files.items())))

    def exec_out(self, *argv: str, timeout_s: float | None = None) -> bytes:
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w") as archive:
            for path in argv[argv.index("-") + 1 :]:
                info = tarfile.TarInfo(path)
                info.size = len(self.files[path])
                archive.addfile(info, io.BytesIO(self.files[path]))
        return out.getvalue()


def play(
    before: dict[str, bytes], killed: dict[str, bytes], restored: dict[str, bytes] | None = None
) -> list[dict[str, Any]]:
    phone = _Phone(before)
    watch = SaveWatch.as_app(phone, PKG, lambda _s: None)
    watch.app_running()
    phone.files = killed
    watch.app_killed()
    phone.files = killed if restored is None else restored
    return watch.app_restored()


OTHER = {"files/other.dat": b"0123456789"}


@pytest.mark.parametrize(
    ("after", "problem"),
    [({SAVE: b""}, "empty"), ({SAVE: b"\0" * 99}, "empty"), ({SAVE: GOOD[:50]}, "broken"), ({}, "missing")],
)
def test_damaged_save_is_found(after: dict[str, bytes], problem: str) -> None:
    [found] = play({SAVE: GOOD, **OTHER}, {**after, **OTHER})
    assert (found["path"], found["problem"], found["format"]) == (SAVE, problem, "json")
    assert found["bytes_before"] == len(GOOD)


def test_healthy_changes_are_not_damage() -> None:
    longer = json.dumps({"level": list(range(50))}).encode()
    assert play({SAVE: GOOD}, {SAVE: longer}) == []
    assert play({SAVE: GOOD}, {SAVE: b"{}"}) == []  # küçük ama sağlam: oyuncu sıfırlamış olabilir
    assert play({"files/a.dat": b"0123456789"}, {"files/a.dat": b"9"}) == []  # biçimi bilinmiyor


def test_app_that_repairs_its_save_is_fine_but_a_fresh_start_is_not() -> None:
    assert play({SAVE: GOOD}, {SAVE: b""}, {SAVE: GOOD}) == []
    [found] = play({SAVE: GOOD}, {SAVE: b""}, {SAVE: b'{"level": []}'})
    assert found["after_restart"] == "rewritten"


def test_backup_next_to_an_unread_file_can_still_repair_it() -> None:
    prefs = "shared_prefs/a.xml"
    assert play({prefs: b"<map><int /></map>"}, {prefs: b"<map>", prefs + ".bak": b"<map></map>"}) == []


def test_temporary_files_may_disappear() -> None:
    names = ("files/save.tmp", "files/logs/a.txt", "files/cache/b.json", "files/x.lock")
    assert play({**dict.fromkeys(names, GOOD), **OTHER}, OTHER) == []


def test_unreadable_phone_reports_nothing() -> None:
    phone = _Phone({SAVE: GOOD})
    watch = SaveWatch.as_root(phone, PKG, lambda _s: None)
    watch.app_running()
    phone.broken = True
    watch.app_killed()
    assert watch.app_restored() == []
    phone.broken, phone.files = False, {}
    watch.app_running()
    watch.app_killed()
    assert watch.app_restored() == []


def test_formats() -> None:
    packed = gzip.compress(GOOD)
    assert [kind_of(d) for d in (GOOD, b"<a/>", packed, packed[:-9], b"{oyun", b"[ayar]\nx=1")] == [
        *("json", "xml", "gzip"),
        *("other", "other", "other"),
    ]


def test_process_death_reports_the_damage_and_the_oracle_turns_it_into_a_finding() -> None:
    performer, _d, _adb, _world, _marked = make_world()
    phone = _Phone({SAVE: GOOD})
    performer.save_watch = lambda: SaveWatch.as_app(phone, PKG, lambda _s: None)
    tag = {"stress": "process_death"}
    performer.perform(action(ActionType.BACKGROUND, duration_ms=1000, **tag), screen())
    phone.files = {SAVE: b""}
    performer.perform(kill(), screen())
    result = performer.perform(action(ActionType.FOREGROUND, via="recents", **tag), screen())
    event = RunEvent(seq=1, ts=1, kind="action_performed", data={"result": result.model_dump(mode="json")})
    oracle, ctx = SaveFileOracle(), RecentCtx([])
    assert result.achieved["saves_checked"] == 1
    [finding] = oracle.on_event(ctx, event)
    assert (finding.rule_id, finding.confidence) == ("STAB-SAVE-001", Confidence.LIKELY)
    assert finding.title == "Uygulama arka planda kapatılınca dosyası boş kaldı: files/save.json"
    assert oracle.on_event(ctx, event) == []  # aynı dosya bir kez
