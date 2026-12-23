"""iOS sürücüsünün saf parçaları (ADR 0052): ağaç, çökme, günlük, depolama, simctl, uygulama paketi."""

from __future__ import annotations

import json
import plistlib
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from aegis.core.errors import ConfigError, DriverError, InstallFailed
from aegis.core.fingerprint import normalize_apple_stack, normalize_native_backtrace
from aegis.core.models import DeviceEventType, ElementType
from aegis.drivers.ios import crash, storage, tree
from aegis.drivers.ios.app import find_wda, read_app
from aegis.drivers.ios.logs import parse, parse_exit, predicate
from aegis.drivers.ios.simctl import Output, Simctl

SECRET = "AGC-7f3a91-0042-x9"


# ------------------------------------------------------------------ ekran ağacı
def node(
    kind: str, frame: tuple[int, int, int, int], *children: dict[str, Any], **more: Any
) -> dict[str, Any]:
    x, y, w, h = frame
    return {
        "type": kind,
        "frame": f"{{{{{x}, {y}}}, {{{w}, {h}}}}}",
        "isVisible": "1",
        "isEnabled": "1",
        "children": list(children),
        **more,
    }


def screen(*children: dict[str, Any]) -> dict[str, Any]:
    return node("Application", (0, 0, 402, 874), node("Window", (0, 0, 402, 874), *children), label="Notlar")


def test_tree_maps_fields_buttons_and_switches() -> None:
    parsed = tree.parse(
        screen(
            node("TextField", (20, 80, 340, 40), rawIdentifier="not", value="Not", placeholderValue="Not"),
            node("SecureTextField", (20, 130, 340, 40), label="Parola", value="•••"),
            node(
                "Button",
                (20, 180, 340, 30),
                node("StaticText", (150, 185, 40, 18), label="Kaydet", value="Kaydet"),
                label="Kaydet",
                rawIdentifier="kaydet",
                traits="Button",
            ),
            node("Switch", (20, 220, 50, 30), rawIdentifier="bildirim", value="1"),
            node("Other", (0, 0, 402, 874)),
        ),
        "test.app",
    )
    field, password, button, switch = parsed.elements
    assert parsed.size == (402, 874)
    assert (field.element_type, field.text, field.hint) == (ElementType.INPUT, "", "Not")
    assert password.password
    assert password.content_desc == "Parola"
    assert (button.text, button.clickable, button.locator.resource_id) == ("Kaydet", True, "kaydet")
    assert switch.checkable
    assert switch.checked


def test_tree_leaves_out_keyboard_scroll_bars_and_hidden_nodes() -> None:
    parsed = tree.parse(
        screen(
            node("Keyboard", (0, 583, 402, 233), node("Key", (2, 590, 40, 54), label="Q")),
            node("Button", (8, 805, 69, 70), label="Emoji", traits="KeyboardKey, Button"),
            node("Other", (328, 388, 30, 46), label="Vertical scroll bar, 2 pages", value="0%"),
            node("Button", (20, 600, 100, 30), label="Altta", isVisible="0"),
            node("Button", (20, 900, 100, 30), label="Dışarıda"),
        ),
        "test.app",
    )
    assert parsed.elements == ()
    assert parsed.keyboard


def test_tree_finds_title_and_back_button() -> None:
    bar = node(
        "NavigationBar",
        (0, 62, 402, 54),
        node("Button", (16, 66, 44, 44), label="Notlar", rawIdentifier="BackButton"),
        node("StaticText", (180, 78, 40, 20), label="Ayarlar"),
        rawIdentifier="Ayarlar",
    )
    parsed = tree.parse(screen(bar), "test.app")
    assert parsed.title == "Ayarlar"
    assert parsed.back is not None
    assert parsed.back.center == (38, 88)
    assert tree.parse(screen(), "test.app").back is None


def test_screen_hash_ignores_text_and_list_length() -> None:
    def rows(count: int, label: str) -> str:
        cells = [node("Cell", (0, 100 + 40 * i, 402, 40), label=f"{label} {i}") for i in range(count)]
        return tree.screen_hash("a", "Notlar", tree.parse(screen(*cells), "a").elements)

    assert rows(4, "x") == rows(9, "y")
    assert rows(1, "x") != rows(4, "x")


# ------------------------------------------------------------------ çökme
STDERR = """*** Terminating app due to uncaught exception 'NSRangeException', reason: '*** index 3'
*** First throw call stack:
(
\t0   CoreFoundation                      0x00000001804f71d0 __exceptionPreprocess + 172
\t1   libobjc.A.dylib                     0x000000018009c094 objc_exception_throw + 72
\t2   CoreFoundation                      0x00000001803c42e8 -[__NSArray0 objectEnumerator] + 0
\t3   Deney                               0x0000000102bfd314 -[Ekran cokme] + 40
\t4   UIKitCore                           0x000000018634d9d0 -[UIApplication sendAction:to:] + 96
)
libc++abi: terminating due to uncaught exception of type NSException
"""


def report(**more: Any) -> dict[str, Any]:
    return {
        "pid": 42,
        "exception": {
            "type": "EXC_BAD_ACCESS",
            "signal": "SIGSEGV",
            "subtype": "KERN_INVALID_ADDRESS at 0x8",
        },
        "faultingThread": 0,
        "threads": [
            {
                "frames": [
                    {"imageIndex": 0, "symbol": "-[Ekran native]", "symbolLocation": 8},
                    {"imageIndex": 1, "symbol": "-[UIApplication sendAction:to:]"},
                    {"imageIndex": 9},
                ]
            }
        ],
        "usedImages": [{"name": "Deney"}, {"name": "UIKitCore"}],
        **more,
    }


def test_exception_is_read_from_the_error_output() -> None:
    event = crash.event_from_stderr("önceki satır\n" + STDERR, "Deney", 42, 5.0)
    assert event is not None
    assert event.type is DeviceEventType.CRASH_MANAGED
    assert event.summary == "NSRangeException: *** index 3"
    assert normalize_apple_stack(event.raw) == "NSRangeException|Deney!-[Ekran cokme]"
    assert "objc_exception_throw" not in event.raw
    assert crash.event_from_stderr("sıradan çıktı", "Deney", 42, 5.0) is None


def test_same_exception_from_report_and_output_has_one_key() -> None:
    thrown = [
        {"imageIndex": 1, "symbol": "__exceptionPreprocess"},
        {"imageIndex": 0, "symbol": "-[Ekran cokme]"},
    ]
    text = STDERR.splitlines()[0]
    event = crash.event_from_report(
        report(lastExceptionBacktrace=thrown, asi={"CoreFoundation": [text]}), "Deney", 1.0
    )
    assert event.type is DeviceEventType.CRASH_MANAGED
    assert normalize_apple_stack(event.raw) == "NSRangeException|Deney!-[Ekran cokme]"


def test_apple_key_without_own_frames_uses_system_frames() -> None:
    assert normalize_apple_stack("X: neden\n  in A!f\n  in B!g") == "X|A!f|B!g"
    assert normalize_apple_stack("") == "unknown"


def test_native_report_uses_the_common_native_key() -> None:
    event = crash.event_from_report(report(), "Deney", 1.0)
    assert event.type is DeviceEventType.CRASH_NATIVE
    assert event.metadata["signal"] == "SIGSEGV"
    assert normalize_native_backtrace(event.raw) == (
        "SIGSEGV|Deney!-[Ekran native]|UIKitCore!-[UIApplication sendAction:to:]|?!?"
    )
    late = crash.event_from_signal("SIGSEGV", 42, 1.0)
    assert normalize_native_backtrace(late.raw) == "SIGSEGV"


def test_report_is_matched_by_process(tmp_path: Path) -> None:
    (tmp_path / "bozuk.ips").write_text("{}\n{yarım", encoding="utf-8")
    (tmp_path / "baska.ips").write_text('{}\n{"pid": 7}', encoding="utf-8")
    assert crash.find_report(tmp_path, 42, 0) is None
    (tmp_path / "bizim.ips").write_text("{}\n" + json.dumps(report()), encoding="utf-8")
    found = crash.find_report(tmp_path, 42, 0)
    assert found is not None
    assert found["exception"]["signal"] == "SIGSEGV"
    assert crash.find_report(tmp_path, 42, 1e12) is None  # başlatmadan önceki rapor
    assert crash.find_report(tmp_path / "yok", 42, 0) is None


SAMPLE = """Call graph:
    850 Thread_1   DispatchQueue_1: com.apple.main-thread  (serial)
    + 850 start  (in dyld) + 1  [0x1]
    +   850 main  (in Deney) + 96  [0x1]
    +     850 {leaf}  (in {module}) + 40  [0x1]
    850 Thread_2
    + 850 thread_start  (in libsystem_pthread.dylib) + 8  [0x1]
"""


def test_sample_tells_a_busy_main_thread_from_an_idle_one() -> None:
    busy = crash.main_thread_busy(SAMPLE.format(leaf="-[Ekran donma]", module="Deney"))
    assert busy == ["Deney!-[Ekran donma]", "Deney!main", "dyld!start"]
    idle = SAMPLE.format(leaf="__CFRunLoopServiceMachPort", module="CoreFoundation")
    assert crash.main_thread_busy(idle) is None
    assert crash.main_thread_busy("sample cannot examine process 1") is None
    reading = SAMPLE.format(leaf="_AXXMIGCopyMultipleAttributeValues", module="AXRuntime")
    assert crash.main_thread_busy(reading) is None  # aracın kendi ağaç isteği


def test_app_code_on_the_stack_does_not_count_the_entry_point() -> None:
    entry = ["UIKitCore!UIApplicationMain", "Deney!main", "dyld!start"]
    assert crash.runs_app_code(["Foundation!sleep", "Deney!-[Ekran donma]", *entry], "Deney")
    assert crash.runs_app_code(["Deney.debug.dylib!Ekran.donma()", *entry], "Deney")
    assert not crash.runs_app_code(["UIKitCore!layout", *entry], "Deney")


def test_swift_fatal_message() -> None:
    text = "Notlar/Depo.swift:12: Fatal error: Unexpectedly found nil while unwrapping an Optional value\n"
    assert crash.swift_fatal(text) == "Unexpectedly found nil while unwrapping an Optional value"
    assert crash.swift_fatal("her şey yolunda") is None


# ------------------------------------------------------------------ günlük
def test_log_line_and_exit_reason() -> None:
    message = (
        "[app<test.app>:17411] Process exited: <RBSProcessExitContext| specific, "
        "status:<RBSProcessExitStatus| domain:signal(2) code:SIGSEGV(11)>>."
    )
    line = parse(
        json.dumps(
            {
                "timestamp": "2026-12-23 04:39:56.845627+0000",
                "processID": 1576,
                "processImagePath": "/x/SpringBoard.app/SpringBoard",
                "eventMessage": message,
            }
        )
    )
    assert line is not None
    assert line.system
    assert line.wall == pytest.approx(1798000796.845627)
    ended = parse_exit(line.text)
    assert ended is not None
    assert (ended.pid, ended.domain, ended.code) == (17411, "signal", "SIGSEGV")
    assert parse_exit("[app<test.app>:1] Now flagged as pending exit") is None
    assert parse("Filtering the log data using ...") is None
    assert parse('{"timestamp": "dün"}') is None


def test_predicate_escapes_quotes() -> None:
    assert '/A\\"B.app/' in predicate('A"B.app', "test.app")


# ------------------------------------------------------------------ depolama
def test_storage_names_the_key_and_column(tmp_path: Path) -> None:
    prefs = tmp_path / "Library" / "Preferences"
    prefs.mkdir(parents=True)
    settings = {"hesap": {"parola": SECRET}, "sayi": 3}
    (prefs / "test.app.plist").write_bytes(plistlib.dumps(settings, fmt=plistlib.FMT_BINARY))
    documents = tmp_path / "Documents"
    documents.mkdir()
    with closing(sqlite3.connect(documents / "notlar.sqlite")) as conn:
        conn.execute("CREATE TABLE notlar (metin TEXT)")
        conn.execute("INSERT INTO notlar VALUES (?)", (SECRET,))
        conn.commit()
    (documents / "g.txt").write_text(f"a {SECRET} b {SECRET}", encoding="utf-8")
    (documents / "buyuk.txt").write_text("x" * 5000, encoding="utf-8")
    snapshot = tmp_path / "Library" / "SplashBoard"
    snapshot.mkdir()
    (snapshot / "s.txt").write_text(SECRET, encoding="utf-8")

    result = storage.scan(tmp_path, [SECRET], max_file_kb=4, max_db_kb=1024)
    assert {(h.store, h.path, h.location) for h in result.hits} == {
        ("prefs", "Library/Preferences/test.app.plist", "hesap.parola"),
        ("db", "Documents/notlar.sqlite", "notlar.metin"),
        ("files", "Documents/g.txt", ""),
    }
    assert all(SECRET not in h.excerpt for h in result.hits)
    assert any("buyuk.txt" in line for line in result.skipped)


def test_storage_survives_a_broken_plist(tmp_path: Path) -> None:
    (tmp_path / "bozuk.plist").write_bytes(b"bplist00" + SECRET.encode())
    assert [h.path for h in storage.scan(tmp_path, [SECRET], 64, 64).hits] == ["bozuk.plist"]


# ------------------------------------------------------------------ simctl
class Commands:
    def __init__(self, answers: dict[str, Output]) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []
        self.env: Mapping[str, str] | None = None

    def __call__(self, argv: Sequence[str], timeout_s: float, env: Mapping[str, str] | None) -> Output:
        self.calls.append(list(argv))
        self.env = env
        return next((out for key, out in self.answers.items() if key in " ".join(argv)), Output(0, ""))


RUNTIMES = {
    "runtimes": [
        {
            "identifier": f"com.apple.CoreSimulator.SimRuntime.iOS-{v.replace('.', '-')}",
            "version": v,
            "isAvailable": available,
            "supportedDeviceTypes": [
                {"name": "iPad Air", "identifier": "ipad"},
                {"name": "iPhone 17 Pro", "identifier": f"pro-{v}", "bundlePath": "/x"},
                {"name": "iPhone 17", "identifier": f"duz-{v}", "bundlePath": "/y"},
            ],
        }
        for v, available in (("9.3", True), ("26.2", True), ("27.0", False))
    ]
}


def test_newest_available_iphone_is_picked() -> None:
    simctl = Simctl(Commands({"runtimes": Output(0, json.dumps(RUNTIMES))}))
    assert simctl.pick_iphone().identifier == "pro-26.2"
    assert simctl.pick_iphone("iPhone 17").identifier == "duz-26.2"
    with pytest.raises(DriverError, match="iPhone 3G"):
        simctl.pick_iphone("iPhone 3G")


def test_launch_passes_environment_and_reads_pid() -> None:
    run = Commands({"launch": Output(0, "test.app: 5735\n")})
    simctl = Simctl(run)
    simctl.udid = "U"
    assert simctl.launch("test.app", "--stdout=/x", env={"USE_PORT": "9"}) == 5735
    assert run.calls == [["xcrun", "simctl", "launch", "--stdout=/x", "U", "test.app"]]
    assert run.env == {"SIMCTL_CHILD_USE_PORT": "9"}


def test_failures_carry_the_message(tmp_path: Path) -> None:
    simctl = Simctl(Commands({"install": Output(1, "", "uygun mimari yok"), "boot": Output(2, "", "yok")}))
    with pytest.raises(InstallFailed, match="uygun mimari yok"):
        simctl.install(tmp_path / "A.app")
    with pytest.raises(DriverError, match="yok"):
        simctl.boot(1)


# ------------------------------------------------------------------ uygulama paketi
def make_app(folder: Path, **more: Any) -> Path:
    folder.mkdir(parents=True)
    info = {"CFBundleIdentifier": "test.app", "CFBundleExecutable": "Notlar", **more}
    (folder / "Info.plist").write_bytes(plistlib.dumps(info))
    return folder


def test_app_bundle_is_read(tmp_path: Path) -> None:
    app = read_app(make_app(tmp_path / "Notlar.app", CFBundleVersion="7"))
    assert (app.bundle_id, app.executable, app.info.version_code) == ("test.app", "Notlar", "7")


def test_device_builds_and_ipa_are_refused(tmp_path: Path) -> None:
    device = make_app(tmp_path / "A.app", CFBundleSupportedPlatforms=["iPhoneOS"])
    with pytest.raises(ConfigError, match="simülatör için derlenmemiş"):
        read_app(device)
    with pytest.raises(ConfigError, match="aegis static"):
        read_app(tmp_path / "A.ipa")
    with pytest.raises(ConfigError, match="CFBundleIdentifier"):
        read_app(make_app(tmp_path / "B.app", CFBundleIdentifier=3))


def test_ready_made_wda_is_found(tmp_path: Path) -> None:
    assert find_wda(str(tmp_path)) is None
    runner = make_app(tmp_path / "wda" / "WebDriverAgentRunner-Runner.app")
    found = find_wda(str(tmp_path))
    assert found is not None
    assert found.path == runner.resolve()
