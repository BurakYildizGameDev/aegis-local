"""Windows sistem ve dosya diyaloglarını sınıflandırma ve düğme bulma (ADR 0042 §7, §8).

Tamamen saf Python'dur; Linux'ta da çalışır.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from aegis.drivers.windows.tree import control_type_name
from aegis.drivers.windows.types import RawNode, WindowInfo

# 1148: dosya adı kutusu; 1152: klasör seçicinin (FOS_PICKFOLDERS) "Klasör" kutusu. Üçüncü turda klasör
# seçici tanınmadı ve keşif 600 eylemin çoğunu sistemin klasör ağacında geçirdi.
_FILE_DIALOG_IDS = frozenset({"1148", "1152", "FileNameControlHost"})
# Eski SHBrowseForFolder ("Klasöre Gözat") diyaloğunun ağaç denetimi
_FOLDER_BROWSER_CLASSES = frozenset({"SHBrowseForFolder ShellNameSpace Control"})
_WER_PROCESSES = frozenset({"werfault.exe", "werfaultsecure.exe"})
_BUTTON_CONTROL_TYPES = frozenset({"Button", "SplitButton"})


class WinDialogKind(StrEnum):
    WER = "wer"
    HUNG = "hung"
    SMARTSCREEN = "smartscreen"
    UAC = "uac"
    FILE_DIALOG = "file_dialog"
    OTHER_APP = "other_app"


@dataclass(frozen=True)
class WinDialog:
    kind: WinDialogKind
    process_name: str
    title: str
    hwnd: int


def _has_file_dialog_node(root: RawNode) -> bool:
    stack = [root]
    while stack:
        node = stack.pop()
        if node.automation_id in _FILE_DIALOG_IDS or node.class_name in _FOLDER_BROWSER_CLASSES:
            return True
        stack.extend(node.children)
    return False


def classify(window: WindowInfo, *, is_target: bool, root: RawNode | None = None) -> WinDialog | None:
    """Ön plandaki pencereyi sistem/dosya/yabancı pencere olarak sınıflandırır."""
    if is_target:
        if window.class_name == "#32770" and root is not None and _has_file_dialog_node(root):
            return WinDialog(
                kind=WinDialogKind.FILE_DIALOG,
                process_name=window.process_name,
                title=window.title,
                hwnd=window.hwnd,
            )
        return None

    proc = window.process_name.casefold()
    if proc in _WER_PROCESSES:
        kind = WinDialogKind.WER
    elif window.class_name == "Ghost":
        kind = WinDialogKind.HUNG
    elif proc == "smartscreen.exe":
        kind = WinDialogKind.SMARTSCREEN
    elif proc == "consent.exe":
        kind = WinDialogKind.UAC
    else:
        kind = WinDialogKind.OTHER_APP
    return WinDialog(kind=kind, process_name=window.process_name, title=window.title, hwnd=window.hwnd)


def normalize_label(text: str) -> str:
    """Düğme etiketini karşılaştırma için normalize eder (`&İptal ` → `iptal`)."""
    return text.replace("&", "").replace("İ", "i").strip().casefold()


def find_button(root: RawNode, names: Sequence[str]) -> RawNode | None:
    """Ön sıralı aramayla verilen adlardan biriyle eşleşen ilk etkin düğmeyi döndürür."""
    wanted = {label for name in names if (label := normalize_label(name))}
    if not wanted:
        return None

    def walk(node: RawNode) -> RawNode | None:
        if (
            control_type_name(node.control_type) in _BUTTON_CONTROL_TYPES
            and node.enabled
            and normalize_label(node.name) in wanted
        ):
            return node
        for child in node.children:
            found = walk(child)
            if found is not None:
                return found
        return None

    return walk(root)
