from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from aegis.core.errors import DriverError, DriverTimeout
from aegis.core.models import ElementType
from aegis.drivers.android.ui import (
    UiReader,
    connect_u2,
    element_type_for,
    l1_screen_hash,
    parse_bounds,
    parse_current_focus,
    parse_hierarchy,
    parse_screen,
    short_activity,
)

from .fakes import FakeAdb, FakeU2, done, fixture

PKG = "com.aegis.target"
SCREEN = (1080, 2400)


def parse(name: str, pkg: str = PKG, allowed: tuple[str, ...] = ()) -> Any:
    return parse_screen(fixture(name), pkg, allowed, SCREEN)


def by_id(elements: Any) -> dict[str | None, Any]:
    return {e.locator.resource_id: e for e in elements}


def test_view_login() -> None:
    screen = parse("ui_view_login.xml")
    ids = by_id(screen.elements)
    assert screen.tree_available
    email, password, button = (
        ids["com.aegis.target:id/email"],
        ids["com.aegis.target:id/password"],
        ids["com.aegis.target:id/login_button"],
    )
    assert (email.element_type, email.editable, email.password) == (ElementType.INPUT, True, False)
    assert password.password
    assert email.text == ""  # ipucu metin olarak raporlanır → boş
    assert email.hint == "E-posta"
    assert email.locator.text is None  # düzenlenebilir alanın metni kimlik olamaz
    assert button.element_type is ElementType.BUTTON
    assert button.locator.text == button.text
    assert button.clickable
    # sistem çubuğu (com.android.systemui) ve çerçeve kapları süzülür
    assert all(e.attributes["package"] == PKG for e in screen.elements)
    assert "android:id/content" not in ids
    assert len(screen.elements) == 4


def test_compose_main_testtags_and_types() -> None:
    elements = parse_hierarchy(fixture("ui_compose_main.xml"), PKG, (), SCREEN)
    ids = by_id(elements)
    assert {"title", "settings_button", "notes_list", "new_note", "note_item"} <= set(ids)
    assert ids["new_note"].element_type is ElementType.BUTTON  # Compose düğmesi android.view.View
    assert ids["notes_list"].element_type is ElementType.CONTAINER
    items = [e for e in elements if e.locator.resource_id == "note_item"]
    assert [e.text for e in items] == ["Alışveriş listesi", "Toplantı notları"]
    assert len({e.element_id for e in elements}) == len(elements)  # kimlikler benzersiz


def test_editor_hides_list_and_keeps_inputs() -> None:
    ids = by_id(parse("ui_view_editor.xml").elements)
    assert "note_item" not in ids
    assert ids["com.aegis.target:id/note_title"].text == "Yeni başlık"
    assert ids["com.aegis.target:id/note_body"].text == ""
    assert ids["com.aegis.target:id/save_button"].clickable


def test_flutter_without_tree() -> None:
    screen = parse("ui_flutter_empty.xml", "com.example.flutterapp")
    assert not screen.tree_available
    assert "com.android.systemui" in screen.packages


def test_anonymous_progress_bar_is_kept() -> None:
    """A14: kimliği ve metni olmayan yüklenme göstergesi NET-CHAOS-002 için gerekli."""

    def node(cls: str) -> str:
        return f'<node class="{cls}" package="com.t" bounds="[10,10][90,90]" />'

    xml = f"<hierarchy>{node('android.widget.ProgressBar')}{node('android.view.View')}</hierarchy>"
    (spinner,) = parse_screen(xml, "com.t").elements
    assert spinner.attributes["progress"] is True
    assert not spinner.clickable


def test_webview_filters_offscreen_and_zero_area() -> None:
    screen = parse("ui_webview.xml", "com.example.web")
    texts = [e.text for e in screen.elements]
    assert "Footer link" not in texts
    assert "zero" not in texts
    kinds = {e.text or e.locator.resource_id: e.element_type for e in screen.elements}
    assert kinds["com.example.web:id/webview"] is ElementType.WEBVIEW
    assert kinds["Sign in"] is ElementType.TEXT
    assert kinds["username"] is ElementType.INPUT
    assert screen.tree_available


def test_dialog_packages_kept_and_foreign_filtered() -> None:
    perm = parse("ui_permission_dialog.xml")
    assert any(e.attributes["package"] == "com.google.android.permissioncontroller" for e in perm.elements)
    web = parse("ui_webview.xml", PKG)  # hedef başka paket → hepsi yabancı
    assert web.elements == ()
    allowed = parse("ui_webview.xml", PKG, ("com.example.web",))
    assert allowed.elements


def test_structural_path_and_stable_ids() -> None:
    first = parse("ui_view_login.xml").elements
    second = parse("ui_view_login.xml").elements
    assert [e.element_id for e in first] == [e.element_id for e in second]
    assert all(e.locator.structural_path.startswith("0/") for e in first)


def test_l1_hash() -> None:
    login = parse("ui_view_login.xml").elements
    main = parse("ui_compose_main.xml").elements
    editor_xml = fixture("ui_view_editor.xml")
    edited = parse_screen(editor_xml.replace("Yeni başlık", "Başka metin"), PKG, (), SCREEN).elements
    original = parse("ui_view_editor.xml").elements
    assert l1_screen_hash(PKG, ".LoginActivity", login) != l1_screen_hash(PKG, ".MainActivity", main)
    assert l1_screen_hash(PKG, ".MainActivity", original) == l1_screen_hash(PKG, ".MainActivity", edited)
    assert l1_screen_hash(PKG, ".MainActivity", main) != l1_screen_hash(PKG, ".MainActivity", original)
    assert l1_screen_hash(PKG, ".A", main).startswith("s:")


def test_helpers() -> None:
    assert parse_bounds("[0,10][20,30]") is not None
    assert parse_bounds("bad") is None
    assert element_type_for("com.google.android.material.chip.Chip", True) is ElementType.BUTTON
    assert element_type_for("android.widget.Switch", False) is ElementType.SWITCH
    assert element_type_for("android.widget.CheckBox", False) is ElementType.CHECKBOX
    assert element_type_for("android.widget.ImageView", False) is ElementType.IMAGE
    assert element_type_for("android.view.View", False) is ElementType.CONTAINER
    assert element_type_for("com.x.Weird", False) is ElementType.UNKNOWN
    assert short_activity(PKG, "com.aegis.target.MainActivity") == ".MainActivity"
    assert short_activity(PKG, "com.other.X") == "com.other.X"
    focus = "  mCurrentFocus=Window{1a2b u0 com.aegis.target/com.aegis.target.LoginActivity}\n"
    assert parse_current_focus(focus) == (PKG, "com.aegis.target.LoginActivity")
    assert parse_current_focus("nothing") is None
    with pytest.raises(DriverError, match="ayrıştırılamadı"):
        parse_screen("<hierarchy><node", PKG)


def test_bad_bounds_and_disabled_attr() -> None:
    xml = (
        '<hierarchy><node index="0" class="android.widget.Button" package="p" text="a" bounds="oops" />'
        '<node index="1" class="android.widget.Button" package="p" text="b" bounds="[0,0][10,10]" />'
        "</hierarchy>"
    )
    [only] = parse_hierarchy(xml, "p")
    assert only.text == "b"
    assert only.enabled  # öznitelik yoksa etkin


# ---------------------------------------------------------------- UiReader
def test_reader_dump_and_fallbacks() -> None:
    adb = FakeAdb()
    device = FakeU2([fixture("ui_view_login.xml")])
    reader = UiReader(device, adb, dump_timeout_s=5)
    raw = reader.read_raw()
    assert (raw.package, raw.source) == (PKG, "u2")

    device.fail.add("dump")
    adb.responses[("exec-out",)] = [done(fixture("ui_view_login.xml"))]
    xml, source = reader.dump()
    assert source == "uiautomator_cli"
    assert "<hierarchy" in xml
    assert ("shell", "uiautomator dump /sdcard/aegis_ui.xml") in adb.calls

    adb.responses[("exec-out",)] = [done("garbage")]
    with pytest.raises(DriverError, match="okunamadı"):
        reader.dump()
    no_cli = UiReader(device, adb, dump_timeout_s=5, fallback_cli=False)
    with pytest.raises(DriverError):
        no_cli.dump()
    reader.close()


def test_reader_compressed_retry_and_watchdog() -> None:
    class Slow(FakeU2):
        def dump_hierarchy(
            self, compressed: bool = False, pretty: bool = False, max_depth: int | None = None
        ) -> str:
            if not compressed:
                import time

                time.sleep(0.5)
            return "" if compressed else "<hierarchy/>"

    reader = UiReader(Slow(), FakeAdb(), dump_timeout_s=0.1, fallback_cli=False)
    with pytest.raises(DriverError, match="sn içinde bitmedi"):
        reader.dump()

    class CompressedOnly(FakeU2):
        def dump_hierarchy(
            self, compressed: bool = False, pretty: bool = False, max_depth: int | None = None
        ) -> str:
            if not compressed:
                raise RuntimeError("HierarchyEmptyError")
            return "<hierarchy/>"

    assert UiReader(CompressedOnly(), FakeAdb()).dump() == ("<hierarchy/>", "u2_compressed")


TARGET_XML = '<hierarchy><node package="com.aegis.target" /></hierarchy>'
OTHER_XML = '<hierarchy><node package="com.android.launcher" /></hierarchy>'


def test_foreground_query_and_tree_are_read_at_the_same_time() -> None:
    both = threading.Barrier(2, timeout=5)  # sırayla okunurlarsa ilki burada takılır ve test düşer

    class Together(FakeU2):
        def dump_hierarchy(self, *args: Any, **kw: Any) -> str:
            both.wait()
            return super().dump_hierarchy(*args, **kw)

        def app_current(self) -> dict[str, Any]:
            both.wait()
            return super().app_current()

    reader = UiReader(Together([TARGET_XML]), FakeAdb())
    assert reader.read_raw().package == PKG
    reader.close()


def test_screen_read_during_a_transition_is_read_again() -> None:
    """Ağaç eski ekrandan, ön plan sorgusu yenisinden gelebilir."""
    device = FakeU2([OTHER_XML, TARGET_XML, TARGET_XML])
    reader = UiReader(device, FakeAdb())
    assert reader.read_raw().xml == TARGET_XML
    assert len(device.log) == 2
    reader.close()


def test_app_that_never_shows_its_own_package_is_not_read_twice_forever() -> None:
    device = FakeU2([OTHER_XML])
    reader = UiReader(device, FakeAdb())
    for _ in range(4):
        reader.read_raw()
    assert len(device.log) == 5  # yalnız ilk okuma yinelendi
    device.screens = [TARGET_XML]
    reader.read_raw()  # bir kez tutunca kural yeniden işler
    device.screens = [OTHER_XML, TARGET_XML]
    assert reader.read_raw().xml == TARGET_XML
    reader.close()


def test_stuck_foreground_query_does_not_block_the_next_read(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    stuck = iter([True])

    class Stuck(FakeU2):
        def app_current(self) -> dict[str, Any]:
            if next(stuck, False):
                release.wait(5)
            return super().app_current()

    monkeypatch.setattr("aegis.drivers.android.ui.APP_TIMEOUT_S", 0.05)
    reader = UiReader(Stuck([TARGET_XML]), FakeAdb())
    with pytest.raises(DriverTimeout, match="ön plan"):
        reader.read_raw()
    monkeypatch.setattr("aegis.drivers.android.ui.APP_TIMEOUT_S", 5)
    assert reader.read_raw().package == PKG
    release.set()
    reader.close()


def test_current_app_fallback() -> None:
    adb = FakeAdb()
    device = FakeU2()
    device.fail.add("app_current")
    adb.shell_handler = lambda argv: (
        done("mCurrentFocus=Window{9 u0 com.aegis.target/com.aegis.target.MainActivity}\n")
        if argv[:2] == ["dumpsys", "window"]
        else None
    )
    reader = UiReader(device, adb)
    assert reader.current_app() == (PKG, "com.aegis.target.MainActivity")
    adb.shell_handler = lambda argv: done("") if argv[:2] == ["dumpsys", "window"] else None
    assert reader.current_app() == ("", "")


def test_reader_paths(tmp_path: Path) -> None:
    assert UiReader.REMOTE_DUMP.startswith("/sdcard/")


def test_screen_size_follows_hierarchy_rotation() -> None:
    """Doğal boyut (1080x2400) dökümün yönüne çevrilir; yatayda sağdaki öğe 'ekran dışı' sayılmaz."""
    from aegis.drivers.android.ui import oriented

    landscape = (
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>\n<hierarchy rotation=\"1\">"
        '<node index="0" text="" resource-id="settings_button" class="android.view.View" '
        'package="com.aegis.target" clickable="true" enabled="true" bounds="[2100,100][2350,200]" />'
        "</hierarchy>"
    )
    parsed = parse_screen(landscape, "com.aegis.target", (), (1080, 2400))
    assert parsed.rotation == 1
    assert parsed.screen_size == (2400, 1080)
    assert [e.locator.resource_id for e in parsed.elements] == ["settings_button"]
    portrait = parse_screen(
        landscape.replace('rotation="1"', 'rotation="0"'), "com.aegis.target", (), (1080, 2400)
    )
    assert portrait.elements == ()
    odd = parse_screen(landscape.replace('rotation="1"', 'rotation="x"'), "com.aegis.target")
    assert (odd.rotation, odd.screen_size) == (0, None)
    assert oriented((1080, 2400), 3) == (2400, 1080)
    assert oriented((1080, 2400), 2) == (1080, 2400)


def test_uiautomator_calls_do_not_wait_five_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gerçek kütüphane sınıfıyla: `click` gibi üst düzey çağrılar da sınırdan geçmeli."""
    uiautomator2 = pytest.importorskip("uiautomator2")
    seen: list[tuple[str, float]] = []

    def record(self: object, method: str, params: object = None, timeout: float = 10) -> object:
        seen.append((method, timeout))
        return True

    monkeypatch.setattr(uiautomator2.Device, "jsonrpc_call", record)
    device = object.__new__(uiautomator2.Device)
    monkeypatch.setattr(uiautomator2, "connect", lambda serial: device)
    connected = connect_u2("emulator-5554")
    connected.jsonrpc.click(1, 2)
    connected.jsonrpc.deviceInfo(http_timeout=5)
    assert seen == [("click", 30.0), ("deviceInfo", 5)]


@pytest.mark.parametrize(
    ("alan", "agac"),
    [
        ("", False),  # Godot: motorun klavye için tuttuğu adsız alan
        ('hint="Kullanıcı adı"', True),
        ('resource-id="com.t:id/ad"', True),
    ],
)
def test_nameless_engine_input_over_a_canvas_is_not_a_form(alan: str, agac: bool) -> None:
    xml = (
        '<hierarchy rotation="0">'
        '<node class="android.widget.FrameLayout" package="com.t" bounds="[0,0][1080,2400]">'
        '<node class="android.view.SurfaceView" package="com.t" bounds="[0,0][1080,2400]" />'
        '<node class="android.widget.EditText" package="com.t" bounds="[0,0][1080,126]" '
        f'focusable="true" {alan} />'
        "</node></hierarchy>"
    )
    assert parse_screen(xml, "com.t", screen=(1080, 2400)).tree_available is agac


def test_nameless_input_without_a_canvas_is_a_form() -> None:
    xml = (
        '<hierarchy rotation="0">'
        '<node class="android.widget.FrameLayout" package="com.t" bounds="[0,0][1080,2400]">'
        '<node class="android.widget.EditText" package="com.t" bounds="[0,0][1080,126]" focusable="true" />'
        "</node></hierarchy>"
    )
    assert parse_screen(xml, "com.t", screen=(1080, 2400)).tree_available
