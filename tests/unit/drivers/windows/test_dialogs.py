from __future__ import annotations

import pytest

from aegis.drivers.windows.dialogs import WinDialogKind, classify, normalize_label
from aegis.drivers.windows.types import RawNode, WindowInfo

CT_BUTTON = 50000
CT_EDIT = 50004
CT_TEXT = 50020
CT_SPLITBUTTON = 50031
CT_WINDOW = 50032
CT_PANE = 50033


def _win(
    *,
    process_name: str = "app.exe",
    class_name: str = "MainWindow",
    title: str = "Pencere",
    hwnd: int = 101,
) -> WindowInfo:
    return WindowInfo(
        hwnd=hwnd,
        pid=1234,
        process_name=process_name,
        class_name=class_name,
        title=title,
        rect=(0, 0, 800, 600),
    )


def test_classify_target_windows() -> None:
    dlg_win = _win(class_name="#32770", title="Aç")
    combo_root = RawNode(
        control_type=CT_WINDOW,
        children=(
            RawNode(
                control_type=CT_PANE,
                children=(RawNode(control_type=CT_EDIT, automation_id="1148"),),
            ),
        ),
    )
    host_root = RawNode(
        control_type=CT_WINDOW,
        children=(RawNode(control_type=CT_EDIT, automation_id="FileNameControlHost"),),
    )
    plain_root = RawNode(
        control_type=CT_WINDOW,
        children=(RawNode(control_type=CT_BUTTON, name="Tamam"),),
    )

    res1 = classify(dlg_win, is_target=True, root=combo_root)
    assert res1 is not None
    assert res1.kind is WinDialogKind.FILE_DIALOG
    assert res1.hwnd == 101

    res2 = classify(dlg_win, is_target=True, root=host_root)
    assert res2 is not None
    assert res2.kind is WinDialogKind.FILE_DIALOG

    assert classify(dlg_win, is_target=True, root=plain_root) is None
    assert classify(dlg_win, is_target=True, root=None) is None
    assert classify(_win(class_name="OtherClass"), is_target=True, root=combo_root) is None


@pytest.mark.parametrize(
    ("process_name", "class_name", "expected"),
    [
        ("WerFault.exe", "#32770", WinDialogKind.WER),
        ("werfaultsecure.exe", "#32770", WinDialogKind.WER),
        ("dwm.exe", "Ghost", WinDialogKind.HUNG),
        ("custom.exe", "Ghost", WinDialogKind.HUNG),
        ("SmartScreen.exe", "ApplicationFrameWindow", WinDialogKind.SMARTSCREEN),
        ("consent.exe", "Credential Dialog Xaml Host", WinDialogKind.UAC),
        ("notepad.exe", "Notepad", WinDialogKind.OTHER_APP),
    ],
)
def test_classify_foreign_windows(
    process_name: str,
    class_name: str,
    expected: WinDialogKind,
) -> None:
    win = _win(process_name=process_name, class_name=class_name, title="Diyalog", hwnd=55)
    dialog = classify(win, is_target=False)
    assert dialog is not None
    assert dialog.kind is expected
    assert dialog.process_name == process_name
    assert dialog.title == "Diyalog"
    assert dialog.hwnd == 55


def test_normalize_label() -> None:
    assert normalize_label("&İptal ") == "iptal"
    assert normalize_label("&Cancel") == "cancel"
    assert normalize_label("Hayır") == "hayır"


@pytest.mark.parametrize(
    "node",
    [
        RawNode(control_type=CT_EDIT, automation_id="1152"),  # klasör seçici (FOS_PICKFOLDERS)
        RawNode(control_type=CT_PANE, class_name="SHBrowseForFolder ShellNameSpace Control"),
    ],
)
def test_folder_pickers_are_file_dialogs(node: RawNode) -> None:
    """(W9) Üçüncü turda klasör seçici tanınmadı; keşif sistemin klasör ağacında takıldı."""
    root = RawNode(control_type=CT_WINDOW, children=(RawNode(control_type=CT_PANE, children=(node,)),))
    res = classify(_win(class_name="#32770", title="Select folder"), is_target=True, root=root)
    assert res is not None
    assert res.kind is WinDialogKind.FILE_DIALOG


@pytest.mark.parametrize(
    ("labels", "title", "expected"),
    [
        (["", "CloseButton", ""], "EditorWindow", True),
        (["Close", "", ""], "Ana", True),
        (["Exit", "", ""], "Ana", True),
        (["Kapat", "", ""], "Ana", True),
        (["", "YesButton", ""], "Exiting the Editor", True),
        (["Yes", "", ""], "Exit application?", True),
        (["Yes", "", ""], "Delete file?", False),
        (["Closed captions", "", ""], "Ana", False),
        (["Enclose", "", ""], "Ana", False),
        (["OK", "", ""], "Ayarlar", False),
    ],
)
def test_close_intent(labels: list[str], title: str, expected: bool) -> None:
    from aegis.drivers.windows.dialogs import is_close_intent

    assert is_close_intent(labels, title) is expected
