"""Uygulamanın sistem günlüğü ve kapanış nedeni (`log stream`) — ADR 0052 §5, §6.

Yalnızca uygulama paketinin içindeki kodun yazdıkları alınır; UIKit ve öteki sistem kitaplıklarının aynı
süreçteki binlerce satırı süzgecin dışında kalır. SpringBoard'un "Process exited" satırı uygulamanın hangi
sinyalle kapandığını anında söyler (çökme raporu geç yazılır). Okuyucu iş parçacığı yalnızca kuyruğa yazar."""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime

MAX_LINES = 5000
_EXIT = re.compile(
    r">:(?P<pid>\d+)\] Process exited: .*?domain:(?P<domain>[\w ]+)\(\d+\) code:(?P<code>[^>]+)>"
)


@dataclass(frozen=True)
class LogLine:
    wall: float  # epoch, sn
    pid: int
    tag: str
    text: str
    system: bool = False  # SpringBoard'un satırı


@dataclass(frozen=True)
class ProcessExit:
    pid: int
    domain: str  # "signal" …
    code: str  # "SIGSEGV", "0" …


def predicate(bundle_folder: str, bundle_id: str) -> str:
    """`bundle_folder`: "Notlar.app"."""
    name, app = (v.replace("\\", "\\\\").replace('"', '\\"') for v in (bundle_folder, bundle_id))
    return (
        f'(processImagePath CONTAINS "/{name}/" AND senderImagePath CONTAINS "/{name}/") OR '
        f'(process == "SpringBoard" AND eventMessage BEGINSWITH "[app<{app}>:" AND '
        'eventMessage CONTAINS "Process exited")'
    )


def parse_exit(text: str) -> ProcessExit | None:
    match = _EXIT.search(text)
    if match is None:
        return None
    return ProcessExit(int(match["pid"]), match["domain"], match["code"].split("(", 1)[0].strip())


def parse(line: str) -> LogLine | None:
    if not line.startswith("{"):
        return None
    try:
        item = json.loads(line)
        wall = datetime.strptime(item["timestamp"], "%Y-%m-%d %H:%M:%S.%f%z").timestamp()
        return LogLine(
            wall=wall,
            pid=int(item.get("processID") or 0),
            tag=str(item.get("category") or item.get("subsystem") or ""),
            text=str(item.get("eventMessage") or ""),
            system=str(item.get("processImagePath") or "").endswith("/SpringBoard"),
        )
    except (ValueError, KeyError, TypeError):
        return None


class LogStream:
    def __init__(self, udid: str, bundle_folder: str, bundle_id: str) -> None:
        self.argv = [
            "xcrun", "simctl", "spawn", udid, "log", "stream",
            "--level", "debug", "--style", "ndjson", "--predicate", predicate(bundle_folder, bundle_id),
        ]  # fmt: skip
        self._lines: deque[str] = deque(maxlen=MAX_LINES)
        self._process: subprocess.Popen[str] | None = None

    def start(self) -> None:
        self._process = subprocess.Popen(
            self.argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        threading.Thread(target=self._read, args=(self._process,), name="ios-log", daemon=True).start()

    def _read(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        with contextlib.suppress(ValueError, OSError):  # kapatılırken okunuyor olabilir
            for line in process.stdout:
                self._lines.append(line)

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def drain(self) -> list[LogLine]:
        out: list[LogLine] = []
        while self._lines:
            parsed = parse(self._lines.popleft())
            if parsed is not None and parsed.text:
                out.append(parsed)
        return out

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
