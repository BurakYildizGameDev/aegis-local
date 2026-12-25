"""Platform-independent tests for Windows process helpers."""

from pathlib import Path

import pytest

from aegis.core.errors import ConfigError
from aegis.drivers.windows.process import (
    AppProcess,
    LaunchPlan,
    ProcInfo,
    expand_data_paths,
    resolve_launch,
    target_pids,
    window_owned,
)
from aegis.drivers.windows.types import WindowInfo


def test_resolve_launch(tmp_path: Path) -> None:
    folder = tmp_path / "app"
    folder.mkdir()
    executable = folder / "one.exe"
    executable.touch()
    assert resolve_launch(folder, None, "auto").kind == "portable"
    assert resolve_launch(folder, "one.exe", "auto").exe_relative == "one.exe"

    installed = tmp_path / "installed.exe"
    installed.touch()
    assert resolve_launch(installed, None, "auto").kind == "installed"

    package = tmp_path / "pkg"
    package.mkdir()
    aumid = resolve_launch(package, "Package_1!App", "auto")
    assert aumid.kind == "aumid"
    assert aumid.app_name == "Package"
    assert aumid.package_family == "Package_1"
    with pytest.raises(ConfigError):
        resolve_launch(package, "Package_1!App", "installed")

    (tmp_path / "x.msi").touch()
    invalid = (
        (tmp_path / "x.msi", None, "auto"),
        (installed, "id", "auto"),
        (folder, None, "aumid"),
        (tmp_path / "missing.exe", None, "auto"),
    )
    for artifact, app_id, launch in invalid:
        with pytest.raises(ConfigError):
            resolve_launch(artifact, app_id, launch)

    plan = resolve_launch(tmp_path / "x.msi", None, "exe", allow_install=True)
    assert (plan.kind, plan.app_name) == ("installer", "x")

    with pytest.raises(ConfigError):
        resolve_launch(folder, "../outside.exe", "auto")
    (folder / "two.exe").touch()
    with pytest.raises(ConfigError, match="adaylar"):
        resolve_launch(folder, None, "auto")
    (folder / "one.exe").unlink()
    (folder / "two.exe").unlink()
    with pytest.raises(ConfigError, match="adaylar"):
        resolve_launch(folder, None, "auto")


def test_target_pids_and_window_owned() -> None:
    procs = [
        ProcInfo(1, 0, "C:\\App\\root.exe", "root"),
        ProcInfo(2, 1, "C:\\Else\\child.exe", "child"),
        ProcInfo(3, 2, "C:\\Else\\grand.exe", "grand"),
        ProcInfo(4, 0, "c:\\app\\helper.exe", "helper"),
        ProcInfo(5, 0, "C:\\Other\\uwp.exe", "uwp", "Fam"),
        ProcInfo(6, 99, "C:\\Else\\orphan-child.exe", "orphan-child"),
        ProcInfo(7, 6, "C:\\Else\\orphan-grandchild.exe", "orphan-grandchild"),
    ]
    ids = target_pids(procs, root_pids={1}, app_dir="c:\\APP", package_family="fam")
    # (W9) Kök yaşarken klasör dışındaki alt süreç (2, 3) başka bir uygulamadır.
    assert ids == {1, 4, 5}
    # Çıkmış kök kümede kalmaz (pid yeniden kullanılabilir); alt süreçleri yine bulunur (başlatıcı devri).
    assert target_pids(procs, root_pids={99}, app_dir=None, package_family=None) == {6, 7}

    frame = WindowInfo(
        10,
        99,
        "",
        "ApplicationFrameWindow",
        "",
        (0, 0, 10, 10),
        child_classes=(("Windows.UI.Core.CoreWindow", 5),),
    )
    assert window_owned(frame, ids)
    assert not window_owned(frame, {4})
    assert window_owned(WindowInfo(11, 4, "", "Other", "", (0, 0, 1, 1)), ids)


def test_expand_data_paths() -> None:
    env = {
        "APPDATA": r"C:\Users\u\AppData\Roaming",
        "LOCALAPPDATA": r"C:\Users\u\AppData\Local",
        "USERPROFILE": r"C:\Users\u",
        "TEMP": r"C:\Temp",
        "PROGRAMDATA": r"C:\ProgramData",
    }
    paths = expand_data_paths(
        [r"%APPDATA%\{app}", r"%USERPROFILE%\AppData\LocalLow\{app}", r"%appdata%\{app}"], "Demo", env
    )
    assert len(paths) == 3
    rejected = [
        "C:\\",
        r"%APPDATA%",
        r"%appdata%",
        r"%APPDATA%" + "\\",
        r"%LOCALAPPDATA%",
        r"%USERPROFILE%",
        r"%TEMP%",
        r"%PROGRAMDATA%",
        r"%APPDATA%\..\x",
        "%MISSING%\\x",
        r"C:\outside\x",
        r"\\sunucu\pay\Demo",
        "//sunucu/pay/Demo",
        r"Demo\data",
        r"C:Demo\data",
    ]
    for value in rejected:
        with pytest.raises(ConfigError):
            expand_data_paths([value], "Demo", env)
    for bad_app in ("", r"..\other", "../other"):
        with pytest.raises(ConfigError):
            expand_data_paths([r"%APPDATA%\{app}"], bad_app, env)


def test_portable_folder_ignores_runtime_helpers(tmp_path: Path) -> None:
    (tmp_path / "App.exe").write_bytes(b"MZ")
    (tmp_path / "createdump.exe").write_bytes(b"MZ")
    plan = resolve_launch(tmp_path, None, "exe")
    assert plan.exe_relative == "App.exe"


def test_browser_opened_by_running_app_is_not_target() -> None:
    """(W9, ADR 0047 §2) İlk gerçek uygulama turunda uygulamanın açtığı bağlantı Edge'i hedef yapmıştı; araç
    web sayfalarına yazmıştı. Klasör içi yardımcılar ve devirdeki başlatıcı alt süreçleri etkilenmez."""
    procs = [
        ProcInfo(1, 0, "C:\\App\\app.exe", "app.exe"),
        ProcInfo(2, 1, "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe", "msedge.exe"),
        ProcInfo(3, 2, "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe", "msedge.exe"),
        ProcInfo(4, 1, "C:\\App\\runtime\\bin\\javaw.exe", "javaw.exe"),
        ProcInfo(5, 1, "C:\\Windows\\explorer.exe", "explorer.exe"),
    ]
    assert target_pids(procs, root_pids={1}, app_dir="C:\\App", package_family=None) == {1, 4}
    # Başlatıcı çıktı, işi klasör dışındaki bir sürece devretti: o süreç hedeftir; tarayıcı yine değildir.
    handoff = [
        ProcInfo(6, 99, "C:\\Users\\u\\AppData\\Local\\Temp\\x\\Real.exe", "Real.exe"),
        ProcInfo(7, 99, "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "chrome.exe"),
    ]
    assert target_pids(handoff, root_pids={99}, app_dir="C:\\App", package_family=None) == {6}
    # Uygulamanın kendisi tarayıcıysa (klasörde) hedeftir.
    own_browser = [ProcInfo(8, 0, "C:\\App\\chrome.exe", "chrome.exe")]
    assert target_pids(own_browser, root_pids={8}, app_dir="C:\\App", package_family=None) == {8}


def test_reused_root_pid_is_not_target() -> None:
    """(W9) Kök çıktı ve pid'i bir sistem sürecine verildi: araç o süreci (yönetici koşucuda) öldürmemeli.
    Kökün çıkmadan önce bıraktığı alt süreç başlatıcı devri sayılır; pid'i devralan sürecin çocukları
    sayılmaz."""
    root_born = 1000.0
    procs = [
        ProcInfo(10, 4, "C:\\Windows\\System32\\svchost.exe", "svchost.exe", created=1500.0),  # pid devralan
        ProcInfo(11, 10, "C:\\Windows\\System32\\WerFault.exe", "WerFault.exe", created=1600.0),
        ProcInfo(12, 10, "C:\\Users\\u\\AppData\\Local\\Real\\real.exe", "real.exe", created=1200.0),  # devir
    ]
    found = target_pids(
        procs, root_pids={10}, app_dir="C:\\App", package_family=None, root_created={10: root_born}
    )
    assert found == {12}
    # Oluşturulma zamanı bilinmiyorsa eski davranış: pid canlıysa kök sayılır.
    assert 10 in target_pids(procs, root_pids={10}, app_dir="C:\\App", package_family=None)


def test_live_root_with_matching_creation_time_and_stale_ppid() -> None:
    root = ProcInfo(20, 1, "C:\\App\\app.exe", "app.exe", created=1000.0)
    helper = ProcInfo(21, 20, "C:\\App\\helper.exe", "helper.exe", created=1001.0)
    # Kökten önce oluşmuş süreç, ppid'i tesadüfen kökün pid'i olsa da onun çocuğu değildir.
    older = ProcInfo(22, 20, "C:\\Tools\\old.exe", "old.exe", created=900.0)
    found = target_pids(
        [root, helper, older],
        root_pids={20},
        app_dir="C:\\App",
        package_family=None,
        root_created={20: 1000.0},
    )
    assert found == {20, 21}
    # Uygulama klasöründeki süreç pid devralan olsa bile yoluyla hedeftir (uygulama kendini yeniden açtı).
    relaunched = ProcInfo(20, 1, "C:\\App\\app.exe", "app.exe", created=2000.0)
    assert target_pids(
        [relaunched], root_pids={20}, app_dir="C:\\App", package_family=None, root_created={20: 1000.0}
    ) == {20}


def test_launch_records_root_creation_time(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import aegis.drivers.windows.process as proc_mod

    class _Popen:
        pid = 4321

        def wait(self) -> int:
            return 0xC0000005  # çıkış izleyicisi hemen durur

        def __init__(self, *args: object, **kwargs: object) -> None:
            del args, kwargs

    class _Proc:
        def __init__(self, pid: int) -> None:
            assert pid == 4321

        def create_time(self) -> float:
            return 1234.5

    exe = tmp_path / "app.exe"
    exe.write_bytes(b"MZ")
    plan = proc_mod.LaunchPlan(
        kind="installed",
        source=exe,
        exe_relative=None,
        exe=exe,
        aumid=None,
        app_name="app.exe",
        package_family=None,
    )
    monkeypatch.setattr(proc_mod, "require_windows", lambda message: None)
    monkeypatch.setattr(proc_mod.subprocess, "Popen", _Popen)
    monkeypatch.setattr(proc_mod.psutil, "Process", _Proc)
    app = proc_mod.AppProcess(plan, tmp_path)
    assert app.launch() == 4321
    assert app._root_created == {4321: 1234.5}


def test_pids_records_identity_excluded(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import aegis.drivers.windows.process as proc_mod

    exe = tmp_path / "app.exe"
    plan = proc_mod.LaunchPlan(
        kind="installed",
        source=exe,
        exe_relative=None,
        exe=exe,
        aumid=None,
        app_name="app.exe",
        package_family=None,
    )
    app = proc_mod.AppProcess(plan, tmp_path)
    app._root_pids = {30}
    app._root_created = {30: 1000.0}
    impostor = ProcInfo(30, 4, "C:\\Windows\\System32\\svchost.exe", "svchost.exe", created=1800.0)
    monkeypatch.setattr(proc_mod, "_processes", lambda family, name: [impostor])
    assert app.pids() == set()
    assert app.identity_excluded == {30: "svchost.exe"}

    # Kök çıktı; pid'i tesadüfen ölü kökünkiyle aynı olan eski bir sürecin ebeveyni sayılıyordu.
    listener = ProcInfo(
        40, 30, "C:\\actions-runner\\bin\\Runner.Listener.exe", "Runner.Listener.exe", created=10.0
    )
    worker = ProcInfo(41, 40, "C:\\actions-runner\\bin\\Runner.Worker.exe", "Runner.Worker.exe", created=20.0)
    monkeypatch.setattr(proc_mod, "_processes", lambda family, name: [listener, worker])
    assert app.pids() == set()
    assert app.identity_excluded == {30: "svchost.exe", 40: "Runner.Listener.exe", 41: "Runner.Worker.exe"}


def test_stale_ppid_process_is_not_handoff_child() -> None:
    """(W9) Kök çıkınca devir kipi açılır. Ebeveyni çoktan çıkmış uzun ömürlü bir sürecin bayat ppid'i ölü
    kökün pid'ine denk gelirse eski kural onu (ve çocuklarını) hedef sayıp öldürüyordu; koşucu ajanı da böyle
    bir süreç olabilir. Kökten sonra oluşan gerçek devir süreci yine hedeftir."""
    procs = [
        ProcInfo(40, 30, "C:\\actions-runner\\bin\\Runner.Listener.exe", "Runner.Listener.exe", created=10.0),
        ProcInfo(41, 40, "C:\\actions-runner\\bin\\Runner.Worker.exe", "Runner.Worker.exe", created=20.0),
        ProcInfo(42, 30, "C:\\Users\\u\\AppData\\Local\\Real\\real.exe", "real.exe", created=1001.0),
    ]
    assert target_pids(procs, root_pids={30}, app_dir="C:\\App", package_family=None) == {40, 41, 42}  # eski
    found = target_pids(
        procs, root_pids={30}, app_dir="C:\\App", package_family=None, root_created={30: 1000.0}
    )
    assert found == {42}


PAINT = ProcInfo(50, 30, "C:\\Windows\\System32\\mspaint.exe", "mspaint.exe")


def test_no_handoff_while_an_own_process_lives() -> None:
    """(W9b) Uygulama kendini yeniden açıp ilk süreci kapattı: kendi süreci yaşarken devir yoktur."""
    own = ProcInfo(31, 30, "C:\\App\\app.exe", "app.exe")
    assert target_pids([own, PAINT], root_pids={30}, app_dir="C:\\App", package_family=None) == {31}


def test_heir_children_are_targets_only_from_its_folder() -> None:
    java = "C:\\Java\\bin"
    procs = [
        ProcInfo(60, 30, f"{java}\\javaw.exe", "javaw.exe"),
        ProcInfo(61, 60, f"{java}\\java.exe", "java.exe"),
        ProcInfo(62, 60, "C:\\Windows\\System32\\notepad.exe", "notepad.exe"),
        ProcInfo(63, 60, "C:\\Java\\bin2\\x.exe", "x.exe"),
    ]
    assert target_pids(procs, root_pids={30}, app_dir="C:\\App", package_family=None) == {60, 61}


def test_app_that_showed_a_window_never_hands_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """(W9b) Gerçek tur: Joplin bir resmi Paint'te açtı, sonra kapandı; araç Paint'te 456 aksiyon yaptı."""
    from aegis.drivers.windows import process as process_mod
    from aegis.drivers.windows import win32

    def window(pid: int) -> WindowInfo:
        return WindowInfo(pid, pid, "x.exe", "X", "X", (0, 0, 10, 10))

    app = ProcInfo(30, 1, "C:\\App\\app.exe", "app.exe")
    alive = [app, PAINT]
    monkeypatch.setattr(process_mod, "require_windows", lambda _msg="": None)
    monkeypatch.setattr(process_mod, "_processes", lambda *_a: list(alive))
    monkeypatch.setattr(win32, "enum_top_windows", lambda: [window(p.pid) for p in alive])
    plan = LaunchPlan("exe", Path("C:/App"), "app.exe", Path("C:/App/app.exe"), None, "app", None)
    proc = AppProcess(plan, tmp_path)
    proc._root_pids = {30}
    assert [w.pid for w in proc.windows()] == [30]
    alive.remove(app)
    assert proc.pids() == set()
    assert proc.windows() == []

    # Penceresiz başlatıcı: devir sürer, devralanın penceresi uygulamayı "kendi penceresini açtı" yapmaz.
    launcher = AppProcess(plan, tmp_path)
    launcher._root_pids = {30}
    assert [w.pid for w in launcher.windows()] == [50]
    assert launcher.pids() == {50}
