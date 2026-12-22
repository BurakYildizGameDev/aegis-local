from aegis.static.windows.frameworks import detect_frameworks


def test_detect_frameworks_rules_and_stable_deduplication() -> None:
    assert detect_frameworks(
        [
            "resources/app.asar",
            "libcef.dll",
            "WebView2Loader.dll",
            "Qt6Core.dll",
            "flutter_windows.dll",
            "Avalonia.Base.dll",
            "Microsoft.WinUI.dll",
            "PresentationFramework.dll",
            "System.Windows.Forms.dll",
        ],
        [],
    ) == ("avalonia", "cef", "electron", "flutter", "qt", "webview2", "winforms", "winui", "wpf")


def test_javafx_takes_precedence_over_swing() -> None:
    assert detect_frameworks(["jvm.dll", "awt.dll", "javafx.controls.jar"], []) == ("javafx",)
    assert detect_frameworks(["jvm.dll", "awt.dll"], []) == ("swing",)


def test_dotnet_refs_and_empty_input() -> None:
    assert detect_frameworks([], []) == ()
    assert detect_frameworks(
        [], ["PresentationFramework", "System.Windows.Forms", "Avalonia.Controls", "Microsoft.WinUI"]
    ) == ("avalonia", "winforms", "winui", "wpf")


def test_win32_fallback() -> None:
    assert detect_frameworks(["sample.exe"], []) == ("win32",)


def test_javafx_inside_jlink_image_marker() -> None:
    """(W9) jlink imajındaki JavaFX analizcinin eklediği sanal adla tanınır (JabRef 6.0)."""
    assert detect_frameworks(
        ["runtime/bin/jvm.dll", "runtime/bin/awt.dll", "<jimage>/javafx.graphics"], []
    ) == ("javafx",)
