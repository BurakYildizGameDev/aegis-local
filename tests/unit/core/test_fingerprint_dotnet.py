""".NET yığın izi parmak izi normalizasyonu golden testleri (ADR 0043)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from aegis.core.fingerprint import (
    FINGERPRINT_VERSION,
    fingerprint,
    normalize_dotnet_frame,
    normalize_dotnet_stack,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "windows" / "eventlog"

REAL_1026_KEY = "System.ArgumentException|AegisTargetWin.EditorForm.Save|AegisTargetWin.Program.Main"


def _read_fixture_1026_text() -> str:
    root = ET.fromstring((FIXTURES / "event_1026.xml").read_text(encoding="utf-8"))
    chunks = [el.text.strip() for el in root.iter() if el.tag.endswith("}Data") and el.text]
    return "\n".join(chunks)


def test_version_stays_two() -> None:
    assert FINGERPRINT_VERSION == 2


def test_dotnet_real_event_1026_fixture_golden() -> None:
    text = _read_fixture_1026_text()
    assert normalize_dotnet_stack(text, ["AegisTargetWin"]) == REAL_1026_KEY
    assert normalize_dotnet_stack(text) == REAL_1026_KEY


def test_dotnet_inner_exception_root_and_section() -> None:
    trace = (
        "Exception Info: System.InvalidOperationException: outer failed\n"
        " ---> System.ArgumentNullException: Value cannot be null.\n"
        "   at AegisTargetWin.Validator.Check(String name) in C:\\src\\Validator.cs:line 12\n"
        "   at AegisTargetWin.Service.Run() in C:\\src\\Service.cs:line 20\n"
        "   --- End of inner exception stack trace ---\n"
        "   at AegisTargetWin.Service.Run() in C:\\src\\Service.cs:line 25\n"
        "   at AegisTargetWin.Program.Main() in C:\\src\\Program.cs:line 10\n"
    )
    assert (
        normalize_dotnet_stack(trace, ["AegisTargetWin"])
        == "System.ArgumentNullException|AegisTargetWin.Validator.Check|AegisTargetWin.Service.Run"
    )

    inline_trace = (
        "Exception Info: System.InvalidOperationException: outer ---> System.IO.IOException: disk full\n"
        "   at AegisTargetWin.Storage.Write() in C:\\src\\Storage.cs:line 8\n"
        "   --- End of inner exception stack trace ---\n"
        "   at AegisTargetWin.Program.Main() in C:\\src\\Program.cs:line 10\n"
    )
    assert (
        normalize_dotnet_stack(inline_trace, ["AegisTargetWin"])
        == "System.IO.IOException|AegisTargetWin.Storage.Write"
    )

    # Kök bölümde frame yoksa ilk boş olmayan bölüme düşer.
    empty_inner = (
        "System.InvalidOperationException: outer\n"
        " ---> System.IO.IOException: inner without stack\n"
        "   --- End of inner exception stack trace ---\n"
        "   at AegisTargetWin.Service.Save() in C:\\src\\Service.cs:line 30\n"
    )
    assert (
        normalize_dotnet_stack(empty_inner, ["AegisTargetWin"])
        == "System.IO.IOException|AegisTargetWin.Service.Save"
    )


def test_dotnet_three_level_nested_exceptions() -> None:
    trace = (
        "Exception Info: System.ApplicationException: top\n"
        " ---> System.InvalidOperationException: mid\n"
        " ---> System.FormatException: root\n"
        "   at AegisTargetWin.Parser.Parse(String raw) in C:\\src\\Parser.cs:line 10\n"
        "   --- End of inner exception stack trace ---\n"
        "   at AegisTargetWin.Service.Process() in C:\\src\\Service.cs:line 20\n"
        "   --- End of inner exception stack trace ---\n"
        "   at AegisTargetWin.Program.Main() in C:\\src\\Program.cs:line 30\n"
    )
    assert (
        normalize_dotnet_stack(trace, ["AegisTargetWin"])
        == "System.FormatException|AegisTargetWin.Parser.Parse"
    )

    empty_root_frames = (
        "System.ApplicationException: top\n"
        " ---> System.InvalidOperationException: mid\n"
        " ---> System.FormatException: root\n"
        "   --- End of inner exception stack trace ---\n"
        "   at AegisTargetWin.Service.Process()\n"
        "   --- End of inner exception stack trace ---\n"
        "   at AegisTargetWin.Program.Main()\n"
    )
    assert (
        normalize_dotnet_stack(empty_root_frames, ["AegisTargetWin"])
        == "System.FormatException|AegisTargetWin.Service.Process"
    )


def test_dotnet_async_previous_location_and_runtime_bridges() -> None:
    trace = (
        "System.InvalidOperationException: async fail\n"
        "   at AegisTargetWin.Repo.<FetchAsync>d__4.MoveNext() in C:\\src\\Repo.cs:line 42\n"
        "--- End of stack trace from previous location ---\n"
        "   at System.Runtime.ExceptionServices.ExceptionDispatchInfo.Throw()\n"
        "   at System.Runtime.CompilerServices.TaskAwaiter.ThrowForNonSuccess(Task task)\n"
        "   at AegisTargetWin.EditorForm.<SaveAsync>d__12.MoveNext() in C:\\src\\Form.cs:line 88\n"
        "--- End of stack trace from previous location where exception was thrown ---\n"
        "   at AegisTargetWin.Program.Main() in C:\\src\\Program.cs:line 15\n"
    )
    expected = (
        "System.InvalidOperationException"
        "|AegisTargetWin.Repo.<FetchAsync>d__N.MoveNext"
        "|AegisTargetWin.EditorForm.<SaveAsync>d__N.MoveNext"
        "|AegisTargetWin.Program.Main"
    )
    assert normalize_dotnet_stack(trace, ["AegisTargetWin"]) == expected
    assert normalize_dotnet_stack(trace) == expected


def test_dotnet_compiler_generated_indices_normalize_identically() -> None:
    trace_a = (
        "Exception Info: System.InvalidOperationException: boom\n"
        "   at AegisTargetWin.EditorForm.<>c__DisplayClass5_0.<Save>b__1() in C:\\a\\Form.cs:line 10\n"
        "   at AegisTargetWin.EditorForm.<>c__DisplayClass2.<Run>b__4() in C:\\a\\Form.cs:line 20\n"
        "   at AegisTargetWin.EditorForm.<SaveAsync>d__7.MoveNext() in C:\\a\\Form.cs:line 30\n"
        "   at AegisTargetWin.EditorForm.<Save>g__Validate|12_0(String s) in C:\\a\\Form.cs:line 40\n"
        "   at AegisTargetWin.EditorForm.<Save>g__Helper|3() in C:\\a\\Form.cs:line 50\n"
    )
    trace_b = (
        "Exception Info: System.InvalidOperationException: boom\n"
        "   at AegisTargetWin.EditorForm.<>c__DisplayClass19_2.<Save>b__8_1() in D:\\b\\Form.cs:line 99\n"
        "   at AegisTargetWin.EditorForm.<>c__DisplayClass9.<Run>b__11() in D:\\b\\Form.cs:line 105\n"
        "   at AegisTargetWin.EditorForm.<SaveAsync>d__23.MoveNext() in D:\\b\\Form.cs:line 120\n"
        "   at AegisTargetWin.EditorForm.<Save>g__Validate|4_2(String s) in D:\\b\\Form.cs:line 130\n"
        "   at AegisTargetWin.EditorForm.<Save>g__Helper|9() in D:\\b\\Form.cs:line 140\n"
    )
    expected = (
        "System.InvalidOperationException"
        "|AegisTargetWin.EditorForm.<>c__DisplayClassN.<Save>b__N"
        "|AegisTargetWin.EditorForm.<>c__DisplayClassN.<Run>b__N"
        "|AegisTargetWin.EditorForm.<SaveAsync>d__N.MoveNext"
        "|AegisTargetWin.EditorForm.<Save>g__Validate"
        "|AegisTargetWin.EditorForm.<Save>g__Helper"
    )
    key_a = normalize_dotnet_stack(trace_a, ["AegisTargetWin"])
    key_b = normalize_dotnet_stack(trace_b, ["AegisTargetWin"])
    assert key_a == expected
    assert key_b == expected
    assert fingerprint("STAB-CRASH-001", key_a) == fingerprint("STAB-CRASH-001", key_b)
    assert normalize_dotnet_frame("System.Runtime.CompilerServices.AsyncTaskMethodBuilder.Start") is None
    assert normalize_dotnet_frame("System.Runtime.ExceptionServices.ExceptionDispatchInfo.Throw") is None


def test_dotnet_line_numbers_and_paths_ignored() -> None:
    trace_a = (
        "Exception Info: System.ArgumentException: bad input\n"
        "   at AegisTargetWin.EditorForm.Save() in C:\\Users\\dev\\Form.cs:line 15\n"
        "   at AegisTargetWin.Program.Main(String[] args) in C:\\Users\\dev\\Program.cs:line 37\n"
    )
    trace_b = (
        "Exception Info: System.ArgumentException: bad input\n"
        "   at AegisTargetWin.EditorForm.Save() in D:\\build\\agent\\Form.cs:line 402\n"
        "   at AegisTargetWin.Program.Main(String[] args)\n"
    )
    assert normalize_dotnet_stack(trace_a, ["AegisTargetWin"]) == REAL_1026_KEY
    assert normalize_dotnet_stack(trace_b, ["AegisTargetWin"]) == REAL_1026_KEY


def test_dotnet_aggregate_exception_ignores_extra_inner_exceptions() -> None:
    trace = (
        "System.AggregateException: One or more errors occurred. (bad arg) (io fail)\n"
        " ---> System.ArgumentException: bad arg\n"
        "   at AegisTargetWin.Worker.Parse(String s) in C:\\src\\Worker.cs:line 10\n"
        "   --- End of inner exception stack trace ---\n"
        " ---> (Inner Exception #1) System.IO.IOException: io fail\n"
        "   at AegisTargetWin.Worker.Read() in C:\\src\\Worker.cs:line 20<---\n"
    )
    assert (
        normalize_dotnet_stack(trace, ["AegisTargetWin"])
        == "System.ArgumentException|AegisTargetWin.Worker.Parse"
    )


def test_dotnet_generic_backtick_and_bare_headers() -> None:
    generic = "MyApp.ResultException`1: failed\n   at MyApp.Service.Run()\n"
    assert normalize_dotnet_stack(generic, ["MyApp"]) == "MyApp.ResultException`1|MyApp.Service.Run"

    generic_typed = "MyApp.ResultException`1[System.String]: failed\n   at MyApp.Service.Run()\n"
    assert normalize_dotnet_stack(generic_typed, ["MyApp"]) == "MyApp.ResultException`1|MyApp.Service.Run"

    bare = "System.NullReferenceException\n   at AegisTargetWin.MainForm.OnClick()\n"
    assert (
        normalize_dotnet_stack(bare, ["AegisTargetWin"])
        == "System.NullReferenceException|AegisTargetWin.MainForm.OnClick"
    )

    header_only = "Exception Info: System.OutOfMemoryException\n"
    assert normalize_dotnet_stack(header_only, ["AegisTargetWin"]) == "System.OutOfMemoryException"


def test_dotnet_app_namespaces_and_max_five_frames() -> None:
    frames = "".join(f"   at Lib.Mod.C{i}.M()\n" for i in range(8))
    assert normalize_dotnet_stack("System.Exception: x\n" + frames).count("|") == 5
    assert normalize_dotnet_stack("System.Exception: x\n" + frames, ["AegisTargetWin"]).count("|") == 5

    mixed = (
        "System.InvalidOperationException: x\n"
        "   at System.Windows.Forms.Control.OnClick(EventArgs e)\n"
        "   at AegisTargetWin.EditorForm.Save()\n"
        "   at System.Windows.Forms.Button.PerformClick()\n"
    )
    assert (
        normalize_dotnet_stack(mixed, ["AegisTargetWin"])
        == "System.InvalidOperationException|AegisTargetWin.EditorForm.Save"
    )


def test_dotnet_without_header_is_unknown() -> None:
    assert normalize_dotnet_stack("garbage") == "unknown"
    assert normalize_dotnet_stack("") == "unknown"
    assert normalize_dotnet_stack("   at AegisTargetWin.Program.Main()\n") == "unknown"


_UI_TOP = """Exception Info: System.ArgumentException: title too long
   at AegisTargetWin.EditorForm.Save() in D:\\a\\aegis-local\\MainForm.cs:line 156
   at AegisTargetWin.EditorForm.<.ctor>b__6_0(Object _, EventArgs _) in D:\\a\\MainForm.cs:line 149
   at System.Windows.Forms.Button.OnClick(EventArgs e)
   at System.Windows.Forms.Button.OnMouseUp(MouseEventArgs mevent)
   at System.Windows.Forms.Control.WmMouseUp(Message& m, MouseButtons button, Int32 clicks)
   at System.Windows.Forms.Control.WndProc(Message& m)
   at System.Windows.Forms.{wndproc}.WndProc(Message& m)
   at System.Windows.Forms.NativeWindow.Callback(HWND hWnd, UInt32 msg, WPARAM wparam, LPARAM l)
   at Windows.Win32.PInvoke.DispatchMessage(MSG* lpMsg)
   at System.Windows.Forms.Application.ThreadContext.RunMessageLoopInner(msoloop reason, ApplicationContext c)
   at System.Windows.Forms.Form.ShowDialog(IWin32Window owner)
"""


def test_dotnet_stops_at_message_dispatch_boundary() -> None:
    # GitHub windows-2022 koşusu 49899117249: aynı WT01 çökmesi iki kez; alt yığın gezinme yoluna
    # (iç içe modal pencereler) ve JIT'e (Button/ButtonBase.WndProc) göre değişiyor, iki bulgu çıkıyordu.
    via_main = _UI_TOP.format(wndproc="Button") + (
        "   at AegisTargetWin.MainForm.Edit(Note note)\n"
        "   at AegisTargetWin.MainForm.<.ctor>b__6_0(Object _, EventArgs _)\n"
        "   at System.Windows.Forms.Application.Run(Form mainForm)\n"
        "   at AegisTargetWin.Program.Main(String[] args)\n"
    )
    via_login = _UI_TOP.format(wndproc="ButtonBase") + (
        "   at AegisTargetWin.LoginForm.OnLogin(Object sender, EventArgs e)\n"
        "   at AegisTargetWin.MainForm.Edit(Note note)\n"
        "   at AegisTargetWin.Program.Main(String[] args)\n"
    )
    expected = "System.ArgumentException|AegisTargetWin.EditorForm.Save|AegisTargetWin.EditorForm.<.ctor>b__N"
    assert normalize_dotnet_stack(via_main, ["AegisTargetWin"]) == expected
    assert normalize_dotnet_stack(via_login, ["AegisTargetWin"]) == expected
    # Uygulama ad alanı bilinmese de sınırın altı anahtara girmez.
    assert normalize_dotnet_stack(via_main) == normalize_dotnet_stack(via_login)


def test_dotnet_wpf_dispatcher_boundary() -> None:
    trace = (
        "System.InvalidOperationException: boom\n"
        "   at MyWpf.MainWindow.OnSave(Object sender, RoutedEventArgs e)\n"
        "   at System.Windows.RoutedEventHandlerInfo.InvokeHandler(Object target, RoutedEventArgs args)\n"
        "   at System.Windows.Threading.ExceptionWrapper.InternalRealCall(Delegate cb, Object a, Int32 n)\n"
        "   at MyWpf.App.Main()\n"
    )
    assert (
        normalize_dotnet_stack(trace, ["MyWpf"]) == "System.InvalidOperationException|MyWpf.MainWindow.OnSave"
    )
