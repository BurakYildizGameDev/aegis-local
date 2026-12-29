"""Dosya seçiciden geçme (ADR 0054). Ekranlar GitHub'daki Android 11, 14 ve 16 emülatörlerinden alındı."""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis.core.models import DeviceEventType, UIElement
from aegis.drivers.android.file_picker import MAX_COMPLETED, MAX_STEPS, PickerState, decide_picker, step
from aegis.drivers.android.ui import parse_hierarchy

from .fakes import fixture
from .test_android_driver import build

PKG = "com.aegis.target"
PICKER = ("com.google.android.documentsui", "com.android.documentsui.picker.PickActivity")


def elements(name: str) -> list[UIElement]:
    return parse_hierarchy(fixture(name), PKG)


@pytest.mark.parametrize(
    ("name", "choice", "text"),
    [
        ("ui_picker_save_api30.xml", "confirm", "SAVE"),
        ("ui_picker_save_api36.xml", "confirm", "SAVE"),
        ("ui_picker_open.xml", "file", "ornek.txt"),
        ("ui_picker_open_api30.xml", "file", "ornek.txt"),
        ("ui_picker_content.xml", "file", "ornek.txt"),  # "Drive", "Media", "Photos" dosya değil
        ("ui_picker_folder_root.xml", "folder", "Alarms"),  # kök klasör verilemez: alt klasöre girilir
        ("ui_picker_folder.xml", "confirm", "USE THIS FOLDER"),
        ("ui_picker_folder_confirm.xml", "confirm", "ALLOW"),
    ],
)
def test_next_tap_on_real_screens(name: str, choice: str, text: str) -> None:
    found = step(elements(name))
    assert found is not None
    assert found.target is not None
    assert (found.choice, found.target.text) == (choice, text)


def test_empty_list_waits_then_cancels() -> None:
    state = PickerState()
    empty = elements("ui_picker_empty_api30.xml")
    assert [decide_picker(empty, state, True).choice for _ in range(6)] == [
        "wait",
        "wait",
        "menu",
        "wait",  # menü açılmadı
        "cancel",
        "cancel",
    ]
    assert state.completed == 0


def test_openings_alternate_between_completing_and_cancelling() -> None:
    save, state, choices = elements("ui_picker_save_api36.xml"), PickerState(), []
    for _ in range(4):
        choices.append(decide_picker(save, state, True).choice)
        state.closed()
    assert choices == ["confirm", "cancel", "confirm", "cancel"]


def test_an_opening_without_files_does_not_use_up_the_turn_to_complete() -> None:
    """KeePassDX: boş "kasa aç" ile "yeni kasa" art arda açılınca yeni kasa hep iptal ediliyordu."""
    empty, save = elements("ui_picker_empty_api30.xml"), elements("ui_picker_save_api36.xml")
    state = PickerState()
    assert [decide_picker(empty, state, True).choice for _ in range(5)][-1] == "cancel"
    state.closed()
    assert decide_picker(save, state, True).choice == "confirm"
    state.closed()
    assert decide_picker(save, state, True).choice == "cancel"


def test_a_picker_that_does_not_close_is_cancelled() -> None:
    save, state = elements("ui_picker_save_api36.xml"), PickerState()
    choices = [decide_picker(save, state, True).choice for _ in range(MAX_STEPS + 2)]
    assert choices == ["confirm"] * MAX_STEPS + ["cancel", "cancel"]


def test_physical_device_and_full_quota_always_cancel() -> None:
    save = elements("ui_picker_save_api36.xml")
    for state, allowed in ((PickerState(), False), (PickerState(completed=MAX_COMPLETED), True)):
        for _ in range(3):
            assert decide_picker(save, state, allowed).choice == "cancel"
            state.closed()


def test_driver_completes_folder_selection_before_the_engine_sees_it(tmp_path: Path) -> None:
    screens = ["ui_picker_folder_root.xml", "ui_picker_folder.xml", "ui_picker_folder_confirm.xml"]
    driver, _, device, target = build(
        tmp_path, [fixture(n) for n in [*screens, "ui_compose_main.xml"]], app=PICKER
    )
    driver.setup(target, None)
    clicks: list[tuple[int, int]] = []

    def click(x: int, y: int) -> None:
        clicks.append((x, y))
        if len(clicks) == len(screens):
            device.app = (PKG, ".MainActivity")

    device.on_click = click
    screen = driver.get_screen()
    assert screen.is_target_app
    events = driver.drain_events()
    assert {e.type for e in events} == {DeviceEventType.SYSTEM_DIALOG}
    assert [e.metadata["choice"] for e in events] == ["folder", "confirm", "confirm"]
    assert len(clicks) == 3


def test_unwanted_files_are_skipped_and_the_rest_take_turns() -> None:
    """(ADR 0071) Uygulamanın istemediği türdeki dosya listede soluk durur; dokunmak bir şey yapmaz."""
    shown = elements("ui_picker_open.xml")
    [title] = [e for e in shown if e.text == "ornek.txt"]
    size = shown[shown.index(title) + 1 :]
    grey = title.model_copy(update={"text": "gri.pdf", "enabled": False})
    second = title.model_copy(update={"text": "ikinci.wav"})
    listed = [grey, *size, title, *size, second, *size]
    names = [found.target.text for t in range(3) if (found := step(listed, t)) and found.target]
    assert names == ["ornek.txt", "ikinci.wav", "ornek.txt"]
    assert step([grey, *size]) is None


@pytest.mark.parametrize("roots", ["ui_picker_audio_roots.xml", "ui_picker_audio_roots_api30.xml"])
def test_empty_recent_list_leads_to_downloads(roots: str) -> None:
    """(ADR 0071) "Son dosyalar" sesleri göstermiyor: Pitcher'da 100 açılışın 100'ü iptal edildi."""
    state = PickerState()
    recent = elements("ui_picker_audio_recent.xml")
    first = [decide_picker(recent, state, True) for _ in range(3)]
    assert [s.choice for s in first] == ["wait", "wait", "menu"]
    assert first[2].target is not None
    assert first[2].target.content_desc == "Show roots"
    root = decide_picker(elements(roots), state, True)
    assert root.target is not None
    assert (root.choice, root.target.text) == ("downloads", "Downloads")
    chosen = decide_picker(elements("ui_picker_audio_downloads.xml"), state, True)
    assert chosen.target is not None
    assert (chosen.choice, chosen.target.text) == ("file", "aegis-ornek.wav")


def test_downloads_is_not_tried_forever_when_no_file_fits() -> None:
    state = PickerState()
    recent, roots, none_fit = (
        elements(f"ui_picker_{n}.xml") for n in ("audio_recent", "audio_roots", "video_downloads")
    )
    for _ in range(2):
        shown = (recent, recent, recent, roots, none_fit, none_fit, none_fit, none_fit)
        assert [decide_picker(s, state, True).choice for s in shown] == [
            *("wait", "wait", "menu", "downloads"),
            *("wait", "scroll", "scroll", "cancel"),
        ]
        state.closed()
    assert [decide_picker(recent, state, True).choice for _ in range(3)] == ["wait", "wait", "cancel"]


def test_file_below_the_fold_is_reached_by_scrolling() -> None:
    """(ADR 0071) Yatayda uygun dosya listenin görünmeyen kısmında kalıyordu (Pitcher, AnDraw)."""
    state = PickerState()
    full = elements("ui_picker_audio_downloads.xml")
    cut = [e for e in full if e.enabled is False or not e.text.startswith("aegis-ornek.wav")]
    recent, roots = elements("ui_picker_audio_recent.xml"), elements("ui_picker_audio_roots.xml")
    shown = [recent, recent, recent, roots, cut, cut, cut, full]
    choices = [decide_picker(s, state, True).choice for s in shown]
    assert choices[-4:] == ["wait", "scroll", "scroll", "file"]


def test_driver_scrolls_the_picker_list(tmp_path: Path) -> None:
    driver, adb, _device, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver.setup(target, None)
    grey = tuple(elements("ui_picker_video_downloads.xml"))
    shown = driver.get_screen().model_copy(update={"foreground_app": PICKER[0], "elements": grey})
    driver._picker = PickerState(route="downloads", waits=2)
    driver._screen_size = (1080, 2400)
    assert driver._handle_dialog(shown)
    assert ("shell", "input swipe 540 1920 540 720 400") in adb.calls


def test_photo_picker_selects_a_photo_and_confirms_multiple_choice() -> None:
    """ADR 0079: Android 13+ fotoğraf seçicisi; 17 uygulamada 78 kez boş geri dönülmüştü."""
    photo = step(elements("ui_photo_picker.xml"))
    assert photo is not None
    assert photo.choice == "file"
    assert photo.target is not None
    assert (photo.target.locator.content_desc or "").startswith(
        "Photo taken"
    )  # "Albümler" ya da "İptal" değil
    chosen = step(elements("ui_photo_picker_selected.xml"))
    assert chosen is not None
    assert chosen.choice == "confirm"
    assert chosen.target is not None
    assert chosen.target.text == "Add (1)"


def test_photo_picker_of_android_16_has_no_ids() -> None:
    photo = step(elements("ui_photo_picker_api36.xml"))
    assert photo is not None
    assert photo.choice == "file"
    assert photo.target is not None
    assert photo.target.bounds.center == (179, 1405)  # fotoğraf
    done = step(elements("ui_photo_picker_selected_api36.xml"))
    assert done is not None
    assert done.choice == "confirm"
    assert done.target is not None
    assert done.target.bounds.center == (907, 2139)  # "Bitti"; "Önizle" ya da "Seçimi kaldır" değil


def test_photo_picker_without_photos_is_cancelled_without_pressing_its_buttons() -> None:
    empty = [e for e in elements("ui_photo_picker.xml") if not e.long_clickable]
    state = PickerState()
    assert [decide_picker(empty, state, True).choice for _ in range(4)] == [
        "wait",
        "wait",
        "cancel",
        "cancel",
    ]
    assert decide_picker(elements("ui_photo_picker.xml"), PickerState(), False).choice == "cancel"
