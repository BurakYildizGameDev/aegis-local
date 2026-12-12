"""ComponentLauncher: komut satırı, tırnaklama ve `am` çıktısının sınıflandırılması (çıktılar API 34)."""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any, cast

import pytest

from aegis.core.errors import DeviceUnavailable, DriverError
from aegis.core.intents import IntentExtra
from aegis.drivers.android.adb import AdbClient, CompletedCommand, quote_shell
from aegis.drivers.android.components import (
    COMPONENT_BAD_INTENT,
    COMPONENT_DENIED,
    COMPONENT_NOT_FOUND,
    DEEP_LINK_UNRESOLVED,
    PROVIDER_ERROR,
    PROVIDER_NO_FILES,
    SERVICE_REFUSED,
    ComponentError,
    ComponentLauncher,
    extra_args,
    parse_rows,
)

HOSTILE: list[str] = json.loads(
    (Path(__file__).resolve().parents[2] / "fixtures/android/hostile_payloads.json").read_text("utf-8")
)
PKG = "com.x"
DENIED = (
    "Starting: Intent { cmp=com.x/.S }\n\nException occurred while executing 'start':\n"
    "java.lang.SecurityException: Permission Denial: starting Intent { cmp=com.x/.S } not exported from uid 1"
)
MISSING = (
    "Starting: Intent { cmp=com.x/.N }\nError type 3\nError: Activity class {com.x/com.x.N} does not exist."
)
BAD = (
    "\nException occurred while executing 'start':\n"
    'java.lang.NumberFormatException: For input string: "99999999999"'
)
DELIVERED = (
    "Starting: Intent { cmp=com.x/.S (has extras) }\n"
    "Warning: Activity not started, intent has been delivered to currently running top-most instance."
)


class Adb:
    def __init__(self, stdout: str = "", rc: int = 0) -> None:
        self.calls: list[list[str]] = []
        self.out = CompletedCommand((), rc, stdout, "", 0.0)

    def shell(self, *argv: str, **_: Any) -> CompletedCommand:
        self.calls.append(list(argv))
        return self.out


def make(stdout: str = "", rc: int = 0) -> tuple[ComponentLauncher, Adb]:
    adb = Adb(stdout, rc)
    return ComponentLauncher(cast(AdbClient, adb), PKG), adb


def test_typed_extras_become_flags() -> None:
    extras = [
        IntentExtra(key="s", type="string", value="A", repeat=3),
        IntentExtra(key="i", type="int", value=-1),
        IntentExtra(key="l", type="long", value=2**40),
        IntentExtra(key="f", type="float", value="NaN"),
        IntentExtra(key="b", type="bool", value=False),
        IntentExtra(key="u", type="uri", value="content://%%"),
        IntentExtra(key="a", type="string_array", value=("", "x,y")),
        IntentExtra(key="n", type="null"),
    ]
    assert quote_shell(extra_args(extras)) == (
        "--es s AAA --ei i -1 --el l 1099511627776 --ef f NaN --ez b false --eu u content://%% "
        "--esa a ',x\\,y' --esn n"
    )


def test_start_activity_full_command() -> None:
    launcher, adb = make("Starting: Intent { }")
    achieved = launcher.start_activity(
        "com.x.V", "a.VIEW", ("c.DEFAULT", "c.B"), "x://1", "text/plain", [IntentExtra(key="k", type="null")]
    )
    assert quote_shell(adb.calls[0]) == (
        "am start -f 0x18000000 -n com.x/com.x.V -a a.VIEW -c c.DEFAULT -c c.B -d x://1 -t text/plain --esn k"
    )
    assert achieved == {"rc": 0, "command": quote_shell(adb.calls[0])}


@pytest.mark.parametrize("payload", [p for p in HOSTILE if "\x00" not in p])
def test_hostile_extras_stay_single_argument(payload: str) -> None:
    """K7: kabuk satırı geri ayrıştırıldığında payload tek ve aynı argümandır — anahtar olarak da."""
    launcher, adb = make()
    key = payload or "k"
    launcher.start_activity(".V", extras=[IntentExtra(key=key, type="string", value=payload)])
    parsed = shlex.split(quote_shell(adb.calls[0]))
    assert parsed[-3:] == ["--es", key, payload]
    assert len(parsed) == 9


def test_service_and_broadcast() -> None:
    launcher, adb = make()
    launcher.start_service(".S", "a.X")
    launcher.send_broadcast("com.y/.R")
    launcher.stop_app()
    assert adb.calls == [
        # Ön plandaki bir uygulamanın çağrısı taklit edilir; izin kendiliğinden düşer.
        ["cmd", "deviceidle", "tempwhitelist", "-d", "10000", "com.x"],
        ["am", "startservice", "-n", "com.x/.S", "-a", "a.X"],
        ["am", "broadcast", "-n", "com.y/.R"],
        ["am", "force-stop", "com.x"],
    ]


@pytest.mark.parametrize(
    ("stdout", "rc", "code"),
    [(DENIED, 255, COMPONENT_DENIED), (MISSING, 0, COMPONENT_NOT_FOUND), (BAD, 255, COMPONENT_BAD_INTENT)],
)
def test_failures_are_classified(stdout: str, rc: int, code: str) -> None:
    launcher, _ = make(stdout, rc)
    with pytest.raises(ComponentError) as err:
        launcher.start_activity(".S")
    assert err.value.code == code
    assert err.value.detail


def test_other_failures_and_echo() -> None:
    launcher, _ = make("error: device offline", 1)
    with pytest.raises(DeviceUnavailable):
        launcher.start_activity(".S")
    launcher, _ = make("boom", 3)
    with pytest.raises(DriverError):
        launcher.start_activity(".S")
    # `am`'ın geri yazdığı payload hata sanılmaz
    launcher, _ = make("Starting: Intent { dat=x://SecurityException does not exist }")
    assert launcher.start_activity(".S")["rc"] == 0


def test_delivered_and_long_command() -> None:
    launcher, _ = make(DELIVERED)
    achieved = launcher.start_activity(".S", extras=[IntentExtra(key="k", type="string", value="A" * 9000)])
    assert achieved["delivered_to_existing"] is True
    assert len(achieved["command"]) == 501


def test_open_uri_is_package_scoped_and_quoted() -> None:
    """Adres bileşen adıyla değil, paketle sınırlı örtük intent ile açılır (gerçek bağlantı gibi)."""
    launcher, adb = make("Starting: Intent { dat=notes://open/... pkg=com.x }")
    launcher.open_uri("notes://open/1';reboot;'", ("c.BROWSABLE",), "text/plain")
    assert shlex.split(quote_shell(adb.calls[0])) == [
        *("am", "start", "-f", "0x18000000", "-a", "android.intent.action.VIEW", "-c", "c.BROWSABLE"),
        *("-d", "notes://open/1';reboot;'", "-t", "text/plain", "com.x"),
    ]


def test_unresolved_uri_has_its_own_code() -> None:
    unresolved = (
        "Starting: Intent { dat=notes://x/... }\n"
        "Error: Activity not started, unable to resolve Intent { dat=notes://x/... pkg=com.x }"
    )
    launcher, _ = make(unresolved)
    with pytest.raises(ComponentError) as err:
        launcher.open_uri("notes://x/1")
    assert err.value.code == DEEP_LINK_UNRESOLVED
    launcher, _ = make(DENIED, 255)
    with pytest.raises(ComponentError) as err:
        launcher.open_uri("notes://x/1")
    assert err.value.code == COMPONENT_DENIED


def test_refused_service_start_has_its_own_code() -> None:
    launcher, _ = make("Starting service: Intent { cmp=com.x/.S }\nError: app is in background uid null")
    with pytest.raises(ComponentError) as err:
        launcher.start_service("com.x.S")
    assert err.value.code == SERVICE_REFUSED


ROWS = (
    "Row: 0 _id=1, title=Alışveriş, body=süt, sahte=1\nRow: 1 _id=2, title=İki\nsatırlı başlık, body=NULL\n"
)


def test_parse_rows_drops_values_and_fake_columns() -> None:
    assert parse_rows(ROWS) == (2, ["_id", "title", "body"])  # değerin içindeki `, sahte=` sütun değil
    assert parse_rows("No result found.\n") == (0, [])


def test_query_provider_returns_only_shape() -> None:
    launcher, adb = make(ROWS)
    achieved = launcher.query_provider("content://a/1';reboot;'", "* FROM sqlite_master --", "1=1) --")
    assert (achieved["rows"], achieved["columns"]) == (2, ["_id", "title", "body"])
    assert "Alışveriş" not in json.dumps(achieved, ensure_ascii=False)
    assert shlex.split(quote_shell(adb.calls[0])) == [
        *("content", "query", "--uri", "content://a/1';reboot;'"),
        *("--projection", "* FROM sqlite_master --", "--where", "1=1) --"),
    ]


def test_read_provider_checks_marker_only() -> None:
    launcher, _ = make("127.0.0.1 localhost\n")
    achieved = launcher.read_provider("content://a/..%2Fhosts", "localhost")
    assert achieved["marker_found"] is True
    assert "127.0.0.1" not in json.dumps(achieved)
    launcher, _ = make("başka içerik")
    assert launcher.read_provider("content://a/x", "localhost")["marker_found"] is False


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("java.lang.IllegalStateException: Could not find provider: a", COMPONENT_NOT_FOUND),
        ("java.lang.SecurityException: Permission Denial: opening provider", COMPONENT_DENIED),
        ("java.io.FileNotFoundException: No files supported by provider at content://a", PROVIDER_NO_FILES),
        ("java.io.FileNotFoundException: open failed: ENOENT", PROVIDER_ERROR),
        ('android.database.sqlite.SQLiteException: unrecognized token: "\'"', PROVIDER_ERROR),
    ],
)
def test_provider_errors(reason: str, code: str) -> None:
    launcher, _ = make(f"Error while accessing provider:a\n{reason}\n\tat x.Y.z(Y.java:1)\n")
    with pytest.raises(ComponentError) as err:
        launcher.query_provider("content://a/")
    assert (err.value.code, err.value.detail) == (code, reason)


def test_row_text_is_not_mistaken_for_an_error() -> None:
    launcher, _ = make("Row: 0 _id=1, body=Permission Denial: SecurityException\n")
    assert launcher.query_provider("content://a/")["rows"] == 1
