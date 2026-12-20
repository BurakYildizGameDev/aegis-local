from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import WindowsStressConfig
from aegis.drivers.windows.stress_ops import StressRefused, StressTarget, WinStressOps


class Api:
    def __init__(self) -> None:
        self.rect = (1, 2, 300, 200)
        self.formats = [13]
        self.text = "saved"
        self.pids = {1}
        self.calls: list[tuple[Any, ...]] = []
        self.fail_paste = False
        self.fail_job_assign = False
        self.fail_clipboard_set = False

    def show_window(self, hwnd: int, cmd: Any) -> None:
        self.calls.append(("show", cmd))

    def set_window_rect(self, hwnd: int, x: int, y: int, w: int, h: int) -> bool:
        self.rect = (x, y, w, h)
        return True

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int] | None:
        return self.rect

    def work_area(self, hwnd: int) -> tuple[int, int, int, int]:
        return (0, 0, 800, 600)

    def window_dpi(self, hwnd: int) -> int:
        return 96

    def post_dpi_changed(self, hwnd: int, dpi: int, rect: tuple[int, int, int, int]) -> bool:
        self.calls.append(("dpi", dpi, rect))
        return True

    def broadcast_setting_change(self, area: str, timeout_ms: int) -> None:
        self.calls.append(("broadcast", area))

    def clipboard_text(self) -> str | None:
        return self.text

    def clipboard_formats(self) -> list[int]:
        return self.formats

    def set_clipboard_text(self, text: str) -> bool:
        self.calls.append(("clipboard", text))
        return not self.fail_clipboard_set

    def restore_clipboard(self, text: str | None, formats: list[int]) -> bool:
        self.calls.append(("restore", text, formats))
        return True

    def send_ctrl_v(self, hwnd: int) -> bool:
        if self.fail_paste:
            raise RuntimeError("failure")
        return True

    def process_memory_bytes(self, pid: int) -> int | None:
        return 10 * 1024 * 1024

    def create_job(self) -> int:
        self.calls.append(("create",))
        return 7

    def assign_job(self, job: int, pid: int) -> bool:
        self.calls.append(("assign", pid))
        return not self.fail_job_assign

    def set_job_memory_limit(self, job: int, limit_bytes: int | None) -> bool:
        self.calls.append(("limit", limit_bytes))
        return True

    def close_handle(self, handle: int) -> None:
        self.calls.append(("close", handle))

    def spawn(self, argv: Sequence[str], cwd: str | None) -> int:
        self.calls.append(("spawn",))
        self.pids.add(2)
        return 2

    def kill_pid(self, pid: int) -> None:
        self.calls.append(("kill", pid))
        self.pids.discard(pid)

    def pids_of(self, exe: str) -> set[int]:
        return set(self.pids)


class Theme:
    def __init__(self) -> None:
        self.value = 1

    def get(self) -> int | None:
        return self.value

    def set(self, value: int) -> None:
        self.value = value


@pytest.fixture
def setup() -> tuple[Api, WinStressOps, FakeClock, Theme]:
    api, clock, theme = Api(), FakeClock(), Theme()
    return api, WinStressOps(api, WindowsStressConfig(), object(), clock, theme), clock, theme  # type: ignore[arg-type]


@pytest.mark.parametrize("size", ["min", "max", "restore", "tiny", "huge", [50, 60]])
def test_resize(setup: Any, size: Any) -> None:
    _, ops, _, _ = setup
    assert ops.run("resize", {"size": size}, None, StressTarget(hwnd=1))["before"] == [1, 2, 300, 200]


@pytest.mark.parametrize("command", ["unknown", "kill_background", "bad"])
def test_unsupported(setup: Any, command: str) -> None:
    with pytest.raises(StressRefused, match="Desteklenmeyen") as exc:
        setup[1].run(command, {}, None, StressTarget())
    assert exc.value.code == "UNSUPPORTED"


def test_dpi_rotates(setup: Any) -> None:
    _, ops, _, _ = setup
    assert [ops.run("dpi_change", {}, None, StressTarget(hwnd=1))["to"] for _ in range(4)] == [
        144,
        192,
        96,
        144,
    ]


def test_paste_restores(setup: Any) -> None:
    api, ops, _, _ = setup
    assert ops.run("paste", {}, "hello", StressTarget(hwnd=1))["restored"]
    assert api.calls[-1] == ("restore", "saved", [13])


def test_paste_restores_on_exception(setup: Any) -> None:
    api, ops, _, _ = setup
    api.fail_paste = True
    with pytest.raises(RuntimeError):
        ops.run("paste", {}, "hello", StressTarget(hwnd=1))
    assert api.calls[-1] == ("restore", "saved", [13])


def test_nontext_clipboard_refused(setup: Any) -> None:
    api, ops, _, _ = setup
    api.formats = [2]
    with pytest.raises(StressRefused) as exc:
        ops.run("paste", {}, None, StressTarget(hwnd=1))
    assert exc.value.code == "CLIPBOARD_BUSY"
    assert not any(x[0] == "clipboard" for x in api.calls)


def test_clipboard_set_failure_is_refused(setup: Any) -> None:
    api, ops, _, _ = setup
    api.fail_clipboard_set = True
    with pytest.raises(StressRefused) as exc:
        ops.run("paste", {}, "hello", StressTarget(hwnd=1))
    assert exc.value.code == "CLIPBOARD_BUSY"
    assert not any(x[0] == "restore" for x in api.calls)


def test_second_kills_new_only(setup: Any) -> None:
    api, ops, _, _ = setup
    result = ops.run("second_instance", {}, None, StressTarget(pid=1, exe="app.exe"))
    assert result["new_pids"] == [2]
    assert ("kill", 2) in api.calls
    assert 1 in api.pids


def test_memory_limit_and_reuse(setup: Any) -> None:
    api, ops, _, _ = setup
    ops.run("trim_memory", {}, None, StressTarget(pid=1))
    ops.run("trim_memory", {}, None, StressTarget(pid=1))
    assert [c[0] for c in api.calls].count("create") == 1
    assert [c[1] for c in api.calls if c[0] == "limit"][-1] is None
    ops.close()
    assert ("close", 7) in api.calls


def test_job_assignment_failure_is_refused(setup: Any) -> None:
    api, ops, _, _ = setup
    api.fail_job_assign = True
    with pytest.raises(StressRefused) as exc:
        ops.run("trim_memory", {}, None, StressTarget(pid=1))
    assert exc.value.code == "JOB_FAILED"


def test_theme_close_restores(setup: Any) -> None:
    _, ops, _, theme = setup
    ops.run("theme_toggle", {}, None, StressTarget())
    assert theme.value == 0
    ops.close()
    assert theme.value == 1


def test_missing_window_is_refused(setup: Any) -> None:
    with pytest.raises(StressRefused) as exc:
        setup[1].run("resize", {}, None, StressTarget())
    assert exc.value.code == "NO_WINDOW"


def test_missing_process_is_refused(setup: Any) -> None:
    with pytest.raises(StressRefused) as exc:
        setup[1].run("trim_memory", {}, None, StressTarget())
    assert exc.value.code == "NO_PROCESS"


def test_missing_executable_is_refused(setup: Any) -> None:
    with pytest.raises(StressRefused) as exc:
        setup[1].run("second_instance", {}, None, StressTarget())
    assert exc.value.code == "NO_PROCESS"


def test_theme_requires_guard(setup: Any) -> None:
    api, _, clock, _ = setup
    ops = WinStressOps(api, WindowsStressConfig(), None, clock)
    with pytest.raises(StressRefused) as exc:
        ops.run("theme_toggle", {}, None, StressTarget())
    assert exc.value.code == "NO_GUARD"


def test_importable() -> None:
    from aegis.drivers.windows import stress_ops

    assert stress_ops.WinStressOps


def test_paste_accepts_windows_synthesized_text_formats(setup: Any) -> None:
    api, ops, _, _ = setup
    api.formats = [13, 1, 16, 7]  # CF_UNICODETEXT + Windows'un eklediği CF_TEXT, CF_LOCALE, CF_OEMTEXT
    assert ops.run("paste", {}, "x", StressTarget(hwnd=1))["restored"]


def test_job_assigned_once_and_recreated_for_new_pid(setup: Any) -> None:
    api, ops, _, _ = setup
    ops.run("trim_memory", {}, None, StressTarget(pid=1))
    ops.run("trim_memory", {}, None, StressTarget(pid=1))
    assert [c for c in api.calls if c[0] == "assign"] == [("assign", 1)]
    ops.run("trim_memory", {}, None, StressTarget(pid=2))
    assert [c for c in api.calls if c[0] == "assign"] == [("assign", 1), ("assign", 2)]
    assert [c[0] for c in api.calls].count("create") == 2


def test_failed_assignment_closes_new_job(setup: Any) -> None:
    api, ops, _, _ = setup
    api.fail_job_assign = True
    with pytest.raises(StressRefused):
        ops.run("trim_memory", {}, None, StressTarget(pid=1))
    assert any(c[0] == "close" for c in api.calls)
    ops.close()
    assert [c[0] for c in api.calls].count("close") == 1
