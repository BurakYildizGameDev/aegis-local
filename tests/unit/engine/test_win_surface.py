"""WinSurfaceFuzzer: Windows saldırı yüzeyi planı (ADR 0046)."""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis.core.config import WindowsSurfaceConfig
from aegis.core.hints import DynamicHints
from aegis.core.models import Action, ActionResult, ActionType, EntryPoints
from aegis.engine.component_fuzzer import ComponentFuzzer, describe_input, load_extra_dictionary
from aegis.engine.win_files import SAMPLE_IDS
from aegis.engine.win_surface import ARG_VALUES, SurfaceCase, WinSurfaceFuzzer, WinSurfaceSetup

from .test_component_fuzzer import APP
from .test_component_fuzzer import setup as android_setup

REPO = Path(__file__).resolve().parents[3]
LINKS = load_extra_dictionary(REPO / "payloads" / "intent_extras.yaml").links


def _fuzzer(
    tmp_path: Path,
    hints: DynamicHints | None = None,
    entry: EntryPoints | None = None,
    seed: int = 1,
    **config: object,
) -> WinSurfaceFuzzer:
    setup = WinSurfaceSetup(WindowsSurfaceConfig(**config), LINKS, tmp_path / "surface_files")  # type: ignore[arg-type]
    return WinSurfaceFuzzer(setup, hints or DynamicHints(), entry or EntryPoints(), seed)


def _ok(action: Action) -> ActionResult:
    return ActionResult(action_id=action.action_id, ok=True, started_at=0.0, ended_at=0.001)


def _fail(action: Action, code: str) -> ActionResult:
    return ActionResult(action_id=action.action_id, ok=False, error_code=code, started_at=0.0, ended_at=0.001)


def _drain(f: WinSurfaceFuzzer) -> list[SurfaceCase]:
    out = []
    while (case := f.next_case()) is not None:
        out.append(case)
    return out


HINTS = DynamicHints(
    deep_link_patterns=("AegisNotes://*",),
    file_types=(".AegisNote",),
    cli_flags=("--self-check", "--logout", "--register", "/Uninstall", "--verbose"),
    urls_in_code=("aegisnotes://open/42", "https://x.test/"),
)


def test_sources_are_merged_lowercased_and_sorted(tmp_path: Path) -> None:
    entry = EntryPoints(schemes=("zeta",), file_types=(".bin",))
    f = _fuzzer(tmp_path, HINTS, entry, schemes=["Alpha"], file_types=["txt"])
    assert [t for t in f.targets if t != "argv"] == [
        "aegisnotes",
        "alpha",
        "zeta",
        ".aegisnote",
        ".bin",
        ".txt",
    ]
    assert "argv" in f.targets


def test_deny_list_drops_dangerous_flags(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, HINTS)
    assert f.denied_flags == ("--logout", "--register", "/Uninstall")
    assert f.skipped["argv_denied"] == 3
    flags = {c.group for c in f.cases if c.kind == "argv"}
    assert flags == {"argv:--self-check", "argv:--verbose", "argv:positional"}


def test_config_flags_added_and_deny_is_case_insensitive(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, DynamicHints(), flags=["--Safe-Mode", "--FACTORY-RESET"])
    assert f.denied_flags == ("--FACTORY-RESET",)
    assert any(c.group == "argv:--Safe-Mode" for c in f.cases)


def test_basic_cases_come_first(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, HINTS)
    first = [(c.component, c.label) for c in f.cases[:9]]
    assert first == [
        ("aegisnotes", "valid"),
        ("aegisnotes", LINKS.segments[0].id),
        (".aegisnote", "file:empty"),
        (".aegisnote", "file:truncated_json"),
        ("argv", "flag:--self-check"),
        ("argv", "flag:--verbose"),
        ("argv", "positional:word"),
    ] + [(c.component, c.label) for c in f.cases[7:9]]
    assert f.cases[0].uri == "aegisnotes://open/42"
    assert f.cases[1].uri == "aegisnotes://open/" + LINKS.segments[0].value


def test_bare_scheme_base_builds_valid_addresses(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, DynamicHints(deep_link_patterns=("aegisnotes://*",)), argv=False)
    uris = [c.uri for c in f.cases]
    assert uris[0] == "aegisnotes://"
    assert uris[1] == "aegisnotes://" + LINKS.segments[0].value  # "aegisnotes:/abc" değil
    assert all(u is not None and u.startswith("aegisnotes://") for u in uris)


def test_code_url_without_path_uses_host_as_root(tmp_path: Path) -> None:
    hints = DynamicHints(deep_link_patterns=("app://*",), urls_in_code=("app://home",))
    f = _fuzzer(tmp_path, hints, argv=False)
    assert f.cases[1].uri == "app://home/" + LINKS.segments[0].value


def test_at_most_two_code_bases_plus_bare(tmp_path: Path) -> None:
    hints = DynamicHints(
        deep_link_patterns=("app://*",), urls_in_code=("app://a/1", "app://b/1", "app://c/1")
    )
    f = _fuzzer(tmp_path, hints, argv=False)
    valid = [c.uri for c in f.cases if c.label == "valid"]
    assert sorted(valid) == ["app://", "app://a/1", "app://b/1"]


def test_all_link_mutations_are_planned(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, DynamicHints(deep_link_patterns=("app://*",)), argv=False)
    labels = {c.label for c in f.cases}
    assert {m.id for m in LINKS.segments} <= labels
    assert {q.id for q in LINKS.queries} <= labels
    long = next(c for c in f.cases if c.label == "segment.long")
    assert long.pad == 10000


def test_file_cases_cover_every_sample(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, DynamicHints(file_types=(".aegisnote",)), argv=False)
    assert sorted(c.label for c in f.cases) == sorted(f"file:{s}" for s in SAMPLE_IDS)
    assert all(c.file and c.file.endswith(".aegisnote") for c in f.cases)


def test_files_written_only_on_first_file_case(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, HINTS, max_file_bytes=2048)
    folder = tmp_path / "surface_files" / "aegisnote"
    assert not folder.exists()
    assert f.next_case() is not None  # uri
    assert not folder.exists()
    f.next_case()
    case = f.next_case()
    assert case is not None
    assert case.kind == "file"
    assert folder.is_dir()
    assert len(list(folder.iterdir())) == len(SAMPLE_IDS)
    assert all(p.stat().st_size <= 2048 for p in folder.iterdir())
    assert f.summary()["files_written"] == {".aegisnote": len(SAMPLE_IDS)}


def test_invalid_file_type_is_skipped(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, DynamicHints(file_types=("../x",)), argv=False)
    assert f.cases == ()
    assert f.skipped["file_type_invalid"] == 1


def test_argv_values_and_forms(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, DynamicHints(cli_flags=("--x1",)))
    args = {c.args for c in f.cases}
    assert ("--x1",) in args
    assert ("--x1=abc",) in args
    assert ("--x1", "abc") in args
    positional = {c.label for c in f.cases if c.group == "argv:positional"}
    assert "positional:empty" not in positional
    assert {f"positional:{i}" for i, _ in ARG_VALUES if i != "empty"} | {"positional:long"} == positional


def test_max_arg_chars_is_respected(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, DynamicHints(cli_flags=("--name",)), max_arg_chars=100)
    for case in f.cases:
        assert sum(len(a) for a in case.args) + len(case.args) - 1 <= 100
    long = next(c for c in f.cases if c.label == "positional:long")
    assert len(long.args[0]) == 100 - 64


def test_disabled_entry_points_are_counted(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, HINTS, uris=False, files=False, argv=False)
    assert f.cases == ()
    assert f.skipped["uris_disabled"] == 1
    assert f.skipped["files_disabled"] == 1
    assert f.skipped["argv_disabled"] == 5


def test_plan_is_deterministic_per_seed(tmp_path: Path) -> None:
    a = _fuzzer(tmp_path, HINTS, seed=7).cases
    b = _fuzzer(tmp_path, HINTS, seed=7).cases
    c = _fuzzer(tmp_path, HINTS, seed=8).cases
    assert a == b
    assert a != c
    assert sorted(map(repr, a)) == sorted(map(repr, c))  # aynı vakalar, farklı sıra


def test_rest_is_interleaved_between_entry_points(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, HINTS)
    basic = 7
    kinds = [c.kind for c in f.cases[basic : basic + 6]]
    assert kinds == ["uri", "file", "argv", "uri", "file", "argv"]


def test_to_action_uri_keeps_pad_in_params(tmp_path: Path) -> None:
    case = SurfaceCase("uri", "app", "segment.long", "uri:app", uri="app://", pad=10)
    action = case.to_action(1500)
    assert action.type is ActionType.OPEN_DEEP_LINK
    assert action.payload == "app://"
    assert action.params == {
        "component": "app",
        "kind": "uri",
        "case": "segment.long",
        "group": "uri:app",
        "settle_ms": 1500,
        "pad": 10,
    }


def test_to_action_argv_and_file(tmp_path: Path) -> None:
    argv = SurfaceCase("argv", "argv", "flag:--x", "argv:--x", args=("--x", "1")).to_action(10)
    assert argv.type is ActionType.START_COMPONENT
    assert argv.params["args"] == ["--x", "1"]
    assert argv.params["kind"] == "argv"
    file = SurfaceCase("file", ".n", "file:empty", "file:.n", file="C:/a/empty.n").to_action(10)
    assert file.params["file"] == "C:/a/empty.n"
    assert file.params["component"] == ".n"


def test_same_crash_exhausts_group(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, DynamicHints(deep_link_patterns=("app://*",)), argv=False, max_same_crash=2)
    planned = len(f.cases)
    f.next_case()
    f.on_crash("app", "uri:app", "k")
    f.on_crash("app", "uri:app", "k")
    assert _drain(f) == []
    assert f.stats.skipped_repeat == planned - 1


def test_hopeless_error_exhausts_group_only(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, HINTS)
    first = f.next_case()
    assert first is not None
    assert first.kind == "uri"
    f.on_result(first.to_action(0), _fail(first.to_action(0), "LAUNCH_FAILED"))
    rest = _drain(f)
    assert all(c.component != "aegisnotes" for c in rest)
    assert any(c.kind == "file" for c in rest)
    assert any(c.kind == "argv" for c in rest)


def test_non_hopeless_error_does_not_exhaust(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, DynamicHints(deep_link_patterns=("app://*",)), argv=False)
    case = f.next_case()
    assert case is not None
    f.on_result(case.to_action(0), _fail(case.to_action(0), "TIMEOUT"))
    assert len(_drain(f)) == len(f.cases) - 1


def test_summary_keys(tmp_path: Path) -> None:
    f = _fuzzer(tmp_path, HINTS)
    case = f.next_case()
    assert case is not None
    f.on_result(case.to_action(0), _ok(case.to_action(0)))
    s = f.summary()
    android = ComponentFuzzer(android_setup(), DynamicHints(), APP, 1).summary()
    assert set(android) <= set(s)  # CLI ve rapor Android anahtarlarını okur
    assert {"denied_flags", "files_written"} <= set(s)
    assert s["cases_run"] == 1
    assert s["launched"] == {"aegisnotes": 1}
    assert s["denied_flags"] == ["--logout", "--register", "/Uninstall"]


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"kind": "argv", "args": ["--x", "B" * 100]}, "argümanlar: `--x` `" + "B" * 80 + "`…(+20)"),
        ({"kind": "file", "file": "C:/yok/bozuk.aegisnote"}, "dosya `bozuk.aegisnote`"),
    ],
)
def test_describe_input_windows(params: dict[str, object], expected: str) -> None:
    action = Action(action_id="A1", type=ActionType.START_COMPONENT, params=params, origin="static")
    assert describe_input(action) == expected


def test_describe_input_file_with_size(tmp_path: Path) -> None:
    path = tmp_path / "x.n"
    path.write_bytes(b"12345")
    action = Action(
        action_id="A1",
        type=ActionType.START_COMPONENT,
        params={"kind": "file", "file": str(path)},
        origin="static",
    )
    assert describe_input(action) == "dosya `x.n` (5 bayt)"


def test_describe_input_android_unchanged() -> None:
    action = Action(
        action_id="A1", type=ActionType.START_COMPONENT, params={"kind": "activity"}, origin="static"
    )
    assert describe_input(action) == "extra'sız başlatma"
