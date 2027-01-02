"""Cihazsız testler için sahte AdbClient: ayarlar ve reverse tablosu bellekte tutulur."""

from __future__ import annotations

import shlex
from collections.abc import Callable
from pathlib import Path
from typing import Any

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
        self.shell_handler: Callable[[list[str]], CompletedCommand | None] | None = None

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

    def exec_out(self, *argv: str, timeout_s: float | None = None) -> bytes:
        self.calls.append(("exec-out", *argv))
        queued = self.responses.get(("exec-out",))
        return queued.pop(0).stdout.encode() if queued else b""

    def _shell(self, argv: list[str]) -> CompletedCommand:
        if self.shell_handler and (answer := self.shell_handler(argv)) is not None:
            return answer
        if argv[:2] == ["settings", "get"]:
            return done(self.settings.get((argv[2], argv[3]), "null") + "\n")
        if argv[:2] == ["settings", "put"]:
            self.settings[(argv[2], argv[3])] = argv[4]
            return done()
        if argv[:2] == ["settings", "delete"]:
            self.settings.pop((argv[2], argv[3]), None)
            return done()
        return done()


class FakeSelector:
    def __init__(self, device: FakeU2, query: dict[str, Any]) -> None:
        self.device = device
        self.query = query

    @property
    def exists(self) -> bool:
        return "resourceId" not in self.query or self.query["resourceId"] not in self.device.missing_ids

    def click(self, timeout: float | None = None) -> None:
        self.device.log.append(("click_selector", self.query.get("resourceId")))
        if self.device.set_text_error:
            raise self.device.set_text_error

    def set_text(self, text: str, timeout: float | None = None) -> None:
        self.device.log.append(("set_text", len(text)))
        if self.device.set_text_error:
            raise self.device.set_text_error
        self.device.text = text[: self.device.max_len]

    def get_text(self, timeout: float | None = None) -> str:
        if self.device.get_text_error:
            raise self.device.get_text_error
        return self.device.text

    def clear_text(self, timeout: float | None = None) -> None:
        self.device.log.append(("clear_selector",))
        if self.device.clear_error:
            raise self.device.clear_error
        self.device.text = ""


class FakeU2:
    """uiautomator2.Device'ın testte kullanılan alt kümesi."""

    def __init__(
        self, screens: list[str] | None = None, app: tuple[str, str] = ("com.aegis.target", ".MainActivity")
    ):
        self.screens = list(screens or [])
        self.app = app
        self.log: list[tuple[Any, ...]] = []
        self.text = ""
        self.max_len = 10**9
        self.set_text_error: Exception | None = None
        self.get_text_error: Exception | None = None
        self.clear_error: Exception | None = None
        self.fail: set[str] = set()
        self.swipe_steps: list[int | None] = []
        self.on_swipe: Callable[[int | None], None] | None = None
        self.missing_ids: set[str] = set()
        self.selectors: list[dict[str, Any]] = []
        self.size = (1080, 2400)
        self.info = {"sdkInt": 34}
        self.on_click: Callable[[int, int], None] | None = None

    def _maybe_fail(self, name: str) -> None:
        if name in self.fail:
            raise RuntimeError(f"{name} başarısız")

    def dump_hierarchy(
        self, compressed: bool = False, pretty: bool = False, max_depth: int | None = None
    ) -> str:
        self.log.append(("dump", compressed))
        self._maybe_fail("dump")
        return self.screens[0] if len(self.screens) == 1 else self.screens.pop(0)

    def app_current(self) -> dict[str, Any]:
        self._maybe_fail("app_current")
        return {"package": self.app[0], "activity": self.app[1]}

    def click(self, x: int | float, y: int | float) -> None:
        self.log.append(("click", x, y))
        self._maybe_fail("click")
        if self.on_click:
            self.on_click(int(x), int(y))

    def long_click(self, x: int | float, y: int | float, duration: float = 0.5) -> None:
        self.log.append(("long_click", x, y, duration))
        self._maybe_fail("long_click")

    def swipe(
        self, fx: Any, fy: Any, tx: Any, ty: Any, duration: float | None = None, steps: int | None = None
    ) -> None:
        self.log.append(("swipe", fx, fy, tx, ty))
        self.swipe_steps.append(steps)
        if self.on_swipe is not None:
            self.on_swipe(steps)
        self._maybe_fail("swipe")

    def press(self, key: int | str) -> None:
        self.log.append(("press", key))
        self._maybe_fail("press")

    def set_orientation(self, value: str) -> None:
        self.log.append(("orientation", value))
        self._maybe_fail("orientation")
        self.size = (2400, 1080) if value in {"l", "r"} else (1080, 2400)

    def window_size(self) -> tuple[int, int]:
        return self.size

    def send_keys(self, text: str, clear: bool = False) -> None:
        self.log.append(("send_keys", len(text)))
        self.text += text

    def clear_text(self) -> None:
        self.log.append(("clear_text",))
        self.text = ""

    def screenshot(self, filename: str) -> None:
        self._maybe_fail("screenshot")
        from PIL import Image

        Image.new("RGB", (32, 32), (0, 0, 0) if "black" in self.fail else (200, 10, 10)).save(filename)

    def stop_uiautomator(self) -> None:
        self.log.append(("stop_uiautomator",))

    def __call__(self, **query: Any) -> FakeSelector:
        self.selectors.append(query)
        return FakeSelector(self, query)


class FakeHub:
    """`LogcatHub` yerine: thread/süreç açmaz; testler satırları `push` ile verir."""

    def __init__(self, adb: Any = None) -> None:
        self.adb = adb
        self.watch: tuple[str, ...] = ()
        self.lines: list[tuple[str, str]] = []
        self.notices: list[dict[str, Any]] = []
        self.started = False
        self.cleared = False
        self.stopped = False
        self.context: list[str] = []

    def start(self, clear: bool = True) -> None:
        self.started, self.cleared = True, clear

    def stop(self, timeout_s: float = 3.0) -> None:
        self.stopped = True

        self.context: list[str] = []

    def push(self, stream: str, text: str) -> None:
        self.lines += [(stream, line) for line in text.splitlines()]
        if stream == "main":
            self.context += text.splitlines()

    def push_context(self, text: str) -> None:
        """Süzgeçten geçmeyen (kuyruğa girmeyen) main satırları: yalnızca kanıt tamponu."""
        self.context += text.splitlines()

    def drain_context(self) -> list[str]:
        lines, self.context = self.context, []
        return lines

    def drain_lines(self) -> list[tuple[str, str]]:
        lines, self.lines = self.lines, []
        return lines

    def drain_notices(self) -> list[dict[str, Any]]:
        notices, self.notices = self.notices, []
        return notices
