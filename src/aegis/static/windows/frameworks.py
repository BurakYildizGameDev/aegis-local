"""(W9, ADR 0047 §5) Arayüz çatısını dosya adlarından ve .NET derleme başvurularından tanır.

Kesin değildir: rapordaki "uygulama türü" satırına ve destek matrisinin ölçümüne girer. Saf işlevdir,
Linux'ta aynı sonucu verir.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import PurePosixPath


def detect_frameworks(file_names: Iterable[str], dotnet_refs: Iterable[str]) -> tuple[str, ...]:
    """Tanınan çatılar, sıralı ve tekrarsız. Hiçbiri yoksa ve bir `.exe` varsa `win32`."""
    names = {name.replace("\\", "/").casefold().lstrip("./") for name in file_names}
    basenames = {PurePosixPath(name).name for name in names}
    found: set[str] = set()
    if "resources/app.asar" in names or "resources/app/package.json" in names:
        found.add("electron")
    if "libcef.dll" in basenames:
        found.add("cef")
    if any(
        n == "webview2loader.dll" or (n.startswith("microsoft.web.webview2.") and n.endswith(".dll"))
        for n in basenames
    ):
        found.add("webview2")
    if any(n in {"qt5core.dll", "qt6core.dll", "qt5widgets.dll", "qt6widgets.dll"} for n in basenames):
        found.add("qt")
    if "flutter_windows.dll" in basenames:
        found.add("flutter")
    refs = {ref.casefold() for ref in dotnet_refs}
    if "presentationframework" in refs or "presentationframework.dll" in basenames:
        found.add("wpf")
    if "system.windows.forms" in refs or "system.windows.forms.dll" in basenames:
        found.add("winforms")
    if any(r == "avalonia" or r.startswith("avalonia.") for r in refs) or "avalonia.base.dll" in basenames:
        found.add("avalonia")
    if "microsoft.winui" in refs or "microsoft.winui.dll" in basenames:
        found.add("winui")
    if "jvm.dll" in basenames:
        if "<jimage>/javafx.graphics" in names or any(
            (n.startswith("javafx") and n.endswith(".jar"))
            or n in {"jfxrt.jar", "glass.dll", "prism_d3d.dll"}
            for n in basenames
        ):
            found.add("javafx")
        elif "awt.dll" in basenames:
            found.add("swing")
    if not found and any(n.endswith(".exe") for n in basenames):
        found.add("win32")
    return tuple(sorted(found))
