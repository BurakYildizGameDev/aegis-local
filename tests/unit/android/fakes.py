"""Cihazsız testler için sahte AdbClient: ayarlar ve reverse tablosu bellekte tutulur."""

from __future__ import annotations

import shlex
from collections.abc import Callable
from pathlib import Path

from aegis.drivers.android.adb import AdbClient, CompletedCommand

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "android"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def done(stdout: str = "", rc: int = 0, stderr: str = "") -> CompletedCommand:
    return CompletedCommand(("adb",), rc, stdout, stderr, 0.0)


class FakeAdb(AdbClient):
    def __init__(self, serial: str | None = "emulator-5554") -> None:
        super().__init__(Path("adb"), serial)
        self.settings: dict[tuple[str, str], str] = {}
        self.reverse: dict[str, str] = {}
        self.calls: list[tuple[str, ...]] = []
        self.fail_on: Callable[[tuple[str, ...]], Exception | None] | None = None
        self.responses: dict[tuple[str, ...], list[CompletedCommand]] = {}

    def for_serial(self, serial: str) -> FakeAdb:
        self.serial = serial
        return self

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        self.calls.append(args)
        if self.fail_on and (error := self.fail_on(args)):
            raise error
        queued = self.responses.get(args[:1]) or self.responses.get(args[:2])
        if queued:
            return queued.pop(0)
        if args[0] == "shell":
            return self._shell(shlex.split(args[1]))
        if args[:2] == ("reverse", "--list"):
            return done("".join(f"{self.serial} {k} {v}\n" for k, v in self.reverse.items()))
        if args[:2] == ("reverse", "--remove"):
            self.reverse.pop(args[2], None)
            return done()
        if args[0] == "reverse":
            self.reverse[args[1]] = args[2]
            return done()
        return done()

    def _shell(self, argv: list[str]) -> CompletedCommand:
        if argv[:2] == ["settings", "get"]:
            return done(self.settings.get((argv[2], argv[3]), "null") + "\n")
        if argv[:2] == ["settings", "put"]:
            self.settings[(argv[2], argv[3])] = argv[4]
            return done()
        if argv[:2] == ["settings", "delete"]:
            self.settings.pop((argv[2], argv[3]), None)
            return done()
        return done()
