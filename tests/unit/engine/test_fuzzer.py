"""Fuzzer birim testleri: vaka yapısı (girdi → geçerli değerler → gönder), gönderim adayı, plan, gezinme."""

from __future__ import annotations

from pathlib import Path

from aegis.core.config import ExploreSection, FuzzSection
from aegis.core.hints import InputConstant
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    Bounds,
    Capability,
    ElementType,
    Locator,
    ScreenState,
    UIElement,
)
from aegis.engine.canary import CanaryFactory, CanaryRegistry
from aegis.engine.fuzzer import (
    ENTER_FAILURES,
    EXPLORE_SLICE,
    FORM_SLICE,
    SECOND_ROUND_PATIENCE,
    Fuzzer,
    form_identity,
    is_submit,
)
from aegis.engine.payloads import PayloadSpec, dictionary, load_library
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.strategies.candidates import ActionPolicy

REPO = Path(__file__).resolve().parents[3]
LIBRARY = load_library(REPO / "payloads" / "fuzz_payloads.yaml")
CAPS = frozenset(Capability)


def _el(
    rid: str, *, editable: bool = False, text: str = "", hint: str = "", password: bool = False, y: int = 0
) -> UIElement:
    bounds = Bounds(x1=0, y1=y, x2=500, y2=y + 80)
    return UIElement(
        element_id=rid,
        element_type=ElementType.INPUT if editable else ElementType.BUTTON,
        text=text,
        hint=hint,
        bounds=bounds,
        clickable=not editable,
        editable=editable,
        password=password,
        locator=Locator(
            resource_id=f"p:id/{rid}", text=text or None, class_name="W", structural_path=rid, bounds=bounds
        ),
    )


def _screen(h: str, *elements: UIElement) -> ScreenState:
    return ScreenState(
        screen_hash=h,
        abstraction_level=1,
        foreground_app="p",
        is_target_app=True,
        elements=elements,
        captured_at=0,
    )


LOGIN = _screen(
    "s:login",
    _el("email", editable=True, hint="E-posta", y=100),
    _el("password", editable=True, password=True, y=200),
    _el("help", text="Yardım", y=300),
    _el("login_button", text="Giriş yap", y=400),
    _el("logout", text="Çıkış", y=500),
)
HOME = _screen("s:home", _el("open", text="Formu aç", y=100))


def _fuzzer(**cfg: object) -> Fuzzer:
    return Fuzzer(
        LIBRARY,
        FuzzSection.model_validate({"max_payloads_per_field": 3, "valid_cases_per_form": 0, **cfg}),
        CanaryRegistry(CanaryFactory("abcdef")),
        5,
        CAPS,
    )


def _drain_case(fuzzer: Fuzzer, screen: ScreenState) -> list[Action]:
    steps = [fuzzer.next_action(screen, ScreenGraph())]
    while fuzzer._unfinished:
        steps.append(fuzzer.next_action(screen, ScreenGraph()))
    return [s for s in steps if s is not None]


def test_submit_detection() -> None:
    assert is_submit(_el("x", text="Kaydet"))
    assert is_submit(_el("x", text="GİRİŞ YAP"))
    assert is_submit(_el("btn_send"))
    assert is_submit(_el("loginButton"))
    assert not is_submit(_el("x", text="Yardım"))
    assert not is_submit(_el("x", editable=True, hint="Kaydet"))


def test_case_is_input_fill_submit_and_skips_dangerous() -> None:
    fuzzer = _fuzzer()
    steps = _drain_case(fuzzer, LOGIN)
    assert [s.type for s in steps] == [ActionType.INPUT_TEXT, ActionType.INPUT_TEXT, ActionType.TAP]
    first, fill, submit = steps
    assert first.origin == fill.origin == submit.origin == "fuzzer"
    assert first.payload_id is not None
    assert not first.payload_id.startswith("valid.")
    assert fill.params["fill"] is True
    assert fill.payload_id in {"valid.email", "valid.password"}
    assert submit.target is not None
    assert submit.target.resource_id == "p:id/login_button"
    assert submit.params == {"submit": True}


def test_valid_password_fill_is_a_password_canary() -> None:
    fuzzer = _fuzzer()
    fills = []
    while fuzzer.has_work(LOGIN):
        fills += [s for s in _drain_case(fuzzer, LOGIN) if s.params.get("fill")]
    pwd = next(s for s in fills if s.payload_id == "valid.password")
    assert pwd.payload is not None
    assert pwd.payload.startswith("Agc!")
    info = fuzzer.registry.info(pwd.params["canary"])  # type: ignore[arg-type]
    assert info is not None
    assert info.kind == "password"
    assert info.origin == "valid_value"


def test_plan_round_robins_fields_and_is_seeded() -> None:
    def targets(seed: int) -> list[str]:
        f = Fuzzer(
            LIBRARY,
            FuzzSection(max_payloads_per_field=3),
            CanaryRegistry(CanaryFactory("abcdef")),
            seed,
            CAPS,
        )
        out = []
        while f.has_work(LOGIN):
            first = _drain_case(f, LOGIN)[0]
            out.append(f"{first.target.resource_id}|{first.payload_id}")  # type: ignore[union-attr]
        return out

    a = targets(5)
    assert len(a) == 6
    assert [t.split("|")[0] for t in a[:2]] == ["p:id/email", "p:id/password"]
    assert a == targets(5)
    assert a != targets(6)


def test_no_submit_when_disabled_and_inline_budget() -> None:
    fuzzer = _fuzzer(submit_after_input=False, inline_cases_per_screen=1)
    assert fuzzer.wants_inline(LOGIN)
    steps = [fuzzer.next_action(LOGIN, ScreenGraph(), inline=True)]
    assert [s.type for s in steps if s] == [ActionType.INPUT_TEXT]
    assert not fuzzer.wants_inline(LOGIN)  # satır içi bütçe bitti
    assert fuzzer.has_work(LOGIN)  # fuzz fazında devam eder


def test_inline_budget_is_shared_by_variants_of_the_same_window() -> None:
    """(W9b) Kararlı kimliği olmayan alanlar formu ekran kimliğine bağlar; fuzz'ın yazdığı metin aynı diyaloğu
    yeni ekran kimliklerine böler. Satır içi bütçe pencere adı başına da sınırlıdır."""

    def variant(h: str, window: str) -> ScreenState:
        field = _el("x", editable=True, y=100)
        field = field.model_copy(update={"locator": field.locator.model_copy(update={"resource_id": None})})
        return _screen(h, field, _el("ok", text="OK", y=200)).model_copy(update={"window_name": window})

    fuzzer = _fuzzer(inline_cases_per_screen=1)
    first, second, other = variant("s:r1", "Replace"), variant("s:r2", "Replace"), variant("s:p", "Prefs")
    assert form_identity(first) != form_identity(second)  # ayrı formlar
    assert fuzzer.wants_inline(first)
    assert fuzzer.next_action(first, ScreenGraph(), inline=True) is not None
    fuzzer.reset_plan()
    assert not fuzzer.wants_inline(second)  # aynı pencere: satır içi bütçe bitti
    assert fuzzer.has_work(second)  # fuzz fazında yapılır
    assert fuzzer.wants_inline(other)


def test_navigates_back_to_unfinished_form() -> None:
    fuzzer = _fuzzer()
    graph = ScreenGraph()
    graph.observe("s:home")
    graph.observe("s:login")
    open_form = Action(
        action_id="A1",
        type=ActionType.TAP,
        target=HOME.elements[0].locator,
        origin="explorer",
        screen_hash_before="s:home",
    )
    graph.record("s:home", open_form, "s:login")
    _drain_case(fuzzer, LOGIN)  # plan oluşur, iş kalır
    step = fuzzer.next_action(HOME, graph)
    assert step is not None
    assert step.type is ActionType.TAP
    assert step.target == open_form.target
    assert step.origin == "fuzzer"
    assert step.action_id == ""


def _two_forms() -> tuple[ScreenState, ScreenState, ScreenState, ScreenGraph]:
    """Ana ekran → not formu (yakın) ve ana ekran → liste → çalıştır formu (uzak); formlardan geri dönülür."""
    note = _screen("s:note", _el("title", editable=True, y=100), _el("save", text="Kaydet", y=200))
    run = _screen("s:run", _el("command", editable=True, y=100), _el("go", text="Gönder", y=200))
    graph = ScreenGraph()
    for h in ("s:home", "s:list", "s:note", "s:run"):
        graph.observe(h)

    def edge(source: str, button: str | None, target: str) -> None:
        action = Action(
            action_id="A",
            type=ActionType.TAP if button else ActionType.BACK,
            target=_el(button).locator if button else None,
            origin="explorer",
            screen_hash_before=source,
        )
        graph.record(source, action, target)

    edge("s:home", "open_note", "s:note")
    edge("s:home", "open_list", "s:list")
    edge("s:list", "open_run", "s:run")
    edge("s:note", None, "s:home")
    edge("s:run", None, "s:list")
    edge("s:list", None, "s:home")
    return HOME, note, run, graph


def test_forms_share_the_time_when_saving_returns_to_the_home_screen() -> None:
    """(Tohum 92) Kaydedince ana ekrana dönülür; hep en yakın forma gidilirse uzaktaki hiç denenmez."""
    fuzzer = _fuzzer(max_payloads_per_field=12)
    home, note, run, graph = _two_forms()
    assert fuzzer.has_work(note)
    assert fuzzer.has_work(run)
    note_plan, run_plan = fuzzer.plans["s:note"], fuzzer.plans["s:run"]
    for _ in range(FORM_SLICE):
        step = fuzzer.next_action(home, graph)
        assert step is not None
        assert step.target is not None
        assert step.target.resource_id == "p:id/open_note"  # eşitlikte yakın olan
        _drain_case(fuzzer, note)
    assert (note_plan.done, run_plan.done) == (FORM_SLICE, 0)
    step = fuzzer.next_action(home, graph)
    assert step is not None
    assert step.target is not None
    assert step.target.resource_id == "p:id/open_list"


def test_form_that_stays_open_gives_way_after_its_slice() -> None:
    fuzzer = _fuzzer(max_payloads_per_field=12)
    _, note, run, graph = _two_forms()
    assert fuzzer.has_work(run)
    for _ in range(FORM_SLICE):
        first = fuzzer.next_action(note, graph)
        assert first is not None
        assert first.type is ActionType.INPUT_TEXT
        while fuzzer._unfinished:
            fuzzer.next_action(note, graph)
    step = fuzzer.next_action(note, graph)
    assert step is not None
    assert step.type is ActionType.BACK
    # Yol çalışmıyorsa (ekran değişmiyor) form bırakılmaz: birkaç denemeden sonra kendi vakaları sürer.
    steps = [fuzzer.next_action(note, graph) for _ in range(4)]
    assert ActionType.INPUT_TEXT in [s.type for s in steps if s is not None]
    # Diğer formun vakası kalmadıysa hiç ayrılmaz.
    alone = _fuzzer(max_payloads_per_field=12)
    while alone.has_work(note):
        assert all(s.type is not ActionType.BACK for s in _drain_case(alone, note))


def test_known_button_is_used_when_the_home_screen_changed() -> None:
    """(T01, tohum 91) Liste dolunca ana ekranın kimliği değişir; formu açan düğme hâlâ oradadır."""
    fuzzer = _fuzzer()
    full = _screen("s:home2", _el("open", text="Formu aç", y=100), _el("other", text="Başka", y=200))
    graph = ScreenGraph()
    for h in ("s:home", "s:home2", "s:other", "s:login"):
        graph.observe(h)

    def tap(source: str, element: UIElement, target: str) -> None:
        action = Action(
            action_id="A",
            type=ActionType.TAP,
            target=element.locator,
            origin="explorer",
            screen_hash_before=source,
        )
        graph.record(source, action, target)

    tap("s:home2", full.elements[1], "s:other")
    tap("s:other", _el("home", text="Ana ekran"), "s:home")
    tap("s:home", HOME.elements[0], "s:login")
    _drain_case(fuzzer, LOGIN)
    step = fuzzer.next_action(full, graph)
    assert step is not None
    assert step.target == HOME.elements[0].locator
    # Kısa yol forma çıkmadıysa bilinen uzun yol izlenir.
    step = fuzzer.next_action(full, graph)
    assert step is not None
    assert step.target == full.elements[1].locator


def test_form_keeps_its_plan_when_content_changes() -> None:
    """Arama sonucu ekranın kimliğini her gönderimde değiştirir; form aynıdır ve plan baştan başlamaz."""
    query, button = _el("search_query", editable=True), _el("search_button", text="Ara")

    def results(n: int) -> ScreenState:
        return _screen(f"s:{n}", query, button, _el(f"row{n}", text=f"Sonuç {n}"))

    fuzzer = _fuzzer()
    sent = []
    idle = 0
    for n in range(200):
        first = fuzzer.next_action(results(n), ScreenGraph())
        idle = 0 if first is not None else idle + 1
        if idle > EXPLORE_SLICE:
            break
        if first is None:  # ikinci turun dilimleri arasında sıra keşifte
            continue
        sent.append(first.payload_id)
        # sonuç, girdiyle gönderim arasında da gelebilir: vaka bölünmez
        submit = fuzzer.next_action(results(n + 1000), ScreenGraph())
        assert submit is not None
        assert submit.params == {"submit": True}
    library = LIBRARY.ui_candidates("search", FuzzSection().categories)
    assert len(sent) == len(set(sent)) == len(library)  # ilk tur ve kalanlar; her payload bir kez
    assert fuzzer.summary()["form_screens"] == 1
    assert fuzzer.summary()["pending"] == 0
    assert not fuzzer.has_work(results(5000))


def test_form_identity_separates_different_forms() -> None:
    query, button = _el("search_query", editable=True), _el("search_button", text="Ara")
    base = form_identity(_screen("s:1", query, button))
    assert base == form_identity(_screen("s:2", query, button, _el("row", text="x")))
    for other in (
        _screen("s:3", query, _el("body", editable=True), button),
        _screen("s:4", query, _el("save", text="Kaydet")),
        _screen("s:5", query, button).model_copy(update={"window_name": ".Baska"}),
    ):
        assert form_identity(other) != base
    # kararlı kimliği olmayan alan (ör. testTag'siz Compose): ekran kimliğine düşer
    bare = query.model_copy(update={"locator": query.locator.model_copy(update={"resource_id": None})})
    assert form_identity(_screen("s:6", bare, button)) == "s:6"
    assert form_identity(_screen("s:7", button)) == "s:7"


def test_search_button_without_field_is_navigation() -> None:
    assert is_submit(_el("open_search", text="Ara"))
    assert not is_submit(_el("open_search", text="Ara"), has_fields=False)
    assert is_submit(_el("send", text="Gönder"), has_fields=False)


def test_queue_dropped_when_screen_changes() -> None:
    fuzzer = _fuzzer()
    first = fuzzer.next_action(LOGIN, ScreenGraph())
    assert first is not None
    assert fuzzer._queue
    assert fuzzer.next_action(HOME, ScreenGraph()) is None  # yol yok, iş yok
    assert fuzzer._queue == []
    # Gönderilemeyen vaka forma dönünce bir kez daha denenir (kaydedince gecikmeli kapanan form).
    again = fuzzer.next_action(LOGIN, ScreenGraph())
    assert again is not None
    assert (again.target, again.payload_id) == (first.target, first.payload_id)
    assert fuzzer.next_action(HOME, ScreenGraph()) is None
    following = fuzzer.next_action(LOGIN, ScreenGraph())
    assert following is not None
    assert (following.target, following.payload_id) != (first.target, first.payload_id)


def test_disabled_without_input_capability() -> None:
    f = Fuzzer(
        LIBRARY, FuzzSection(), CanaryRegistry(CanaryFactory("abcdef")), 1, frozenset({Capability.TAP})
    )
    assert not f.enabled
    assert f.next_action(LOGIN, ScreenGraph()) is None


# ---------------------------------------------------------------- uygulama sözlüğü (A16, ADR 0034)
NOTE = _screen("s:note", _el("body", editable=True, hint="Not", y=100), _el("save", text="Kaydet", y=200))


def _values(fuzzer: Fuzzer, screen: ScreenState) -> list[tuple[str, str | None]]:
    out = []
    while fuzzer.has_work(screen):
        first = _drain_case(fuzzer, screen)[0]
        out.append((str(first.payload_id), first.payload))
    return out


def test_dictionary_is_interleaved_and_keeps_the_general_plan() -> None:
    plain = _values(_fuzzer(max_payloads_per_field=6), NOTE)
    fuzzer = _fuzzer(max_payloads_per_field=6, max_dictionary_per_field=3)
    words = [InputConstant(value=v, source="native") for v in ("n1", "n2", "n3")]
    fuzzer.dictionary = tuple(dictionary([*words, InputConstant(value="d1", source="dex")]))
    mixed = _values(fuzzer, NOTE)
    assert [p for p in mixed if p[0].startswith("app.")] == [
        ("app.native_001", "n1"),
        ("app.dex_002", "d1"),  # kaynaklar dönüşümlü
        ("app.native_003", "n2"),
    ]
    assert [p[0].startswith("app.") for p in mixed[:6]] == [False, False, True] * 2
    assert [p[0] for p in mixed if not p[0].startswith("app.")] == [p[0] for p in plain]


def test_dictionary_respects_field_types_and_can_be_disabled() -> None:
    words = ("boom", "4821", "a@x.test")
    specs = tuple(dictionary(InputConstant(value=v, source="dex") for v in words))
    assert [s.value for s in specs if s.accepts("number")] == ["4821"]
    assert [s.value for s in specs if s.accepts("email")] == ["a@x.test"]
    assert [s.value for s in specs if s.accepts("free_text")] == list(words)
    fuzzer = _fuzzer(max_dictionary_per_field=0)
    fuzzer.dictionary = specs
    assert not any(i.startswith("app.") for i, _ in _values(fuzzer, NOTE))


def _submitted(screen: ScreenState) -> str | None:
    fuzzer = _fuzzer()
    fuzzer.policy = ActionPolicy.from_config(ExploreSection())  # gerçek koşudaki tehlikeli düğme desenleri
    last = _drain_case(fuzzer, screen)[-1]
    return last.target.resource_id if last.type is ActionType.TAP and last.target else None


def test_unknown_button_below_the_fields_is_the_submit() -> None:
    """Ölçülen hata: "Çalıştır" düğmeli formda payload'lar yazıldı ama hiç gönderilmedi (T04)."""
    field = _el("native_input", editable=True, y=100)
    menu, run, help_ = (
        _el("menu", text="Menü", y=0),
        _el("native_run", text="Çalıştır", y=200),
        _el("h", y=400),
    )
    assert _submitted(_screen("s:a", menu, field, help_, run)) == "p:id/native_run"
    assert _submitted(_screen("s:b", menu, field, run, _el("save", text="Kaydet", y=600))) == "p:id/save"
    assert _submitted(_screen("s:c", menu, field)) is None  # alanın üstündeki düğme gönderim değildir
    assert _submitted(_screen("s:d", field, _el("logout", text="Hesabı sil", y=200))) is None  # tehlikeli


def _at(element: UIElement, x1: int, y1: int, x2: int, y2: int) -> UIElement:
    return element.model_copy(update={"bounds": Bounds(x1=x1, y1=y1, x2=x2, y2=y2)})


def test_unknown_button_on_the_same_row_is_the_submit() -> None:
    """(W10, WT02) Düğme alanın sağında: çökerten metin yazılıyor ama gönderilmiyordu."""
    field = _at(_el("native_input", editable=True, y=0), 340, 324, 600, 347)
    run = _at(_el("native_run", text="Çalıştır", y=0), 606, 324, 681, 349)
    other = _at(_el("more", text="Daha", y=0), 700, 324, 760, 349)
    left = _at(_el("menu", text="Menü", y=0), 200, 324, 330, 349)
    below = _at(_el("go", text="Başlat", y=0), 340, 400, 440, 430)
    assert _submitted(_screen("s:r1", left, field, other, run)) == "p:id/native_run"
    assert _submitted(_screen("s:r2", field, run, below)) == "p:id/go"  # alttaki düğme önceliklidir
    assert _submitted(_screen("s:r3", left, field)) is None


def test_guessed_submit_also_tries_the_other_buttons() -> None:
    """(W10, WN01b) İki eylemli formda ikinci düğme hiçbir metni almıyordu."""
    fuzzer = _fuzzer(max_payloads_per_field=4)
    fuzzer.policy = ActionPolicy.from_config(ExploreSection())
    form = _screen(
        "s:two",
        _el("input", editable=True, y=100),
        _el("first", text="Yığın taşması", y=200),
        _el("second", text="Tampon taşması", y=300),
    )
    pressed = []
    for _ in range(4):
        last = _drain_case(fuzzer, form)[-1]
        assert last.target is not None
        pressed.append(last.target.resource_id)
    assert pressed == ["p:id/first", "p:id/second"] * 2


def test_long_texts_are_shared_between_guessed_buttons() -> None:
    """(W11, WN01b) İki uzun metin de tek sayılı vakaya düşünce ikisi de ilk düğmeye gidiyordu."""
    fuzzer = _fuzzer(max_payloads_per_field=1)
    fuzzer.policy = ActionPolicy.from_config(ExploreSection())
    form = _screen(
        "s:long",
        _el("input", editable=True, y=100),
        _el("first", text="Yığın taşması", y=200),
        _el("second", text="Tampon taşması", y=300),
    )
    plan = fuzzer._plan_for(form)
    assert plan is not None
    signature = plan.pending[0][0]
    specs = [
        PayloadSpec(id=f"t.{n}", category="t", generator="repeat", params={"char": "a", "count": count})
        for n, count in enumerate((256, 3, 5001, 3))
    ]
    plan.pending = [(signature, spec) for spec in specs]
    pressed = []
    for _ in specs:
        last = _drain_case(fuzzer, form)[-1]
        assert last.target is not None
        pressed.append(last.target.resource_id)
    assert pressed == ["p:id/first", "p:id/second", "p:id/second", "p:id/second"]


def _check(rid: str, text: str, y: int, checked: bool = False) -> UIElement:
    bounds = Bounds(x1=0, y1=y, x2=500, y2=y + 40)
    return UIElement(
        element_id=rid,
        element_type=ElementType.CHECKBOX,
        text=text,
        bounds=bounds,
        clickable=True,
        checkable=True,
        checked=checked,
        locator=Locator(
            resource_id=f"p:id/{rid}", text=text, class_name="W", structural_path=rid, bounds=bounds
        ),
    )


SETTINGS = _screen(
    "s:settings",
    _el("server", editable=True, hint="Sunucu adresi", y=100),
    _check("cache", "Deneysel önbellek", 150),
    _check("wipe", "Hesabı sil", 200),
    _el("save", text="Kaydet", y=300),
)


def test_options_leave_default_once_and_stay_there() -> None:
    """(W8) İlk vaka varsayılanla gider; sonraki vaka kutuyu çevirir; kutu kalıcıysa bir daha dokunulmaz
    (çift sayıda çevirme seçeneği yine kapatırdı). Tehlikeli adlı kutu (hesabı sil) hiç çevrilmez."""
    fuzzer = Fuzzer(
        LIBRARY,
        FuzzSection.model_validate({"max_payloads_per_field": 6}),
        CanaryRegistry(CanaryFactory("abcdef")),
        5,
        CAPS,
        ActionPolicy.from_config(ExploreSection()),
    )
    first = _drain_case(fuzzer, SETTINGS)
    second = _drain_case(fuzzer, SETTINGS)
    assert not any(s.params.get("toggle_option") for s in first)
    toggles = [s for s in second if s.params.get("toggle_option")]
    assert [t.target.resource_id for t in toggles if t.target] == ["p:id/cache"]
    assert second[-1].params == {"submit": True}
    assert second.index(toggles[0]) < len(second) - 1  # gönderimden önce
    persisted = _screen(
        "s:settings",
        _el("server", editable=True, hint="Sunucu adresi", y=100),
        _check("cache", "Deneysel önbellek", 150, checked=True),
        _check("wipe", "Hesabı sil", 200),
        _el("save", text="Kaydet", y=300),
    )
    third = _drain_case(fuzzer, persisted)
    assert not any(s.params.get("toggle_option") for s in third)
    fourth = _drain_case(fuzzer, SETTINGS)  # form ayarı tutmuyor: yine varsayılandan çevrilir
    assert [s.target.resource_id for s in fourth if s.params.get("toggle_option") and s.target] == [
        "p:id/cache"
    ]


def test_options_toggle_can_be_disabled() -> None:
    fuzzer = _fuzzer(toggle_options=False)
    steps = _drain_case(fuzzer, SETTINGS) + _drain_case(fuzzer, SETTINGS)
    assert not any(s.params.get("toggle_option") for s in steps)


def test_case_interrupted_by_another_window_is_retried_once() -> None:
    """(W11) Metin yazıldıktan sonra başka pencere öne geçince vaka kayboluyordu (WT01, ARM64)."""
    fuzzer = _fuzzer()
    graph = ScreenGraph()
    first = fuzzer.next_action(LOGIN, graph)
    assert first is not None
    assert fuzzer.requeue_interrupted()
    fuzzer.reset_plan()
    again = fuzzer.next_action(LOGIN, graph)
    assert again is not None
    assert (again.target, again.payload_id) == (first.target, first.payload_id)
    assert not fuzzer.requeue_interrupted()  # sürekli araya giren pencere aynı vakayı döndürüp durmaz
    fuzzer.reset_plan()
    following = fuzzer.next_action(LOGIN, graph)
    assert following is not None
    assert (following.target, following.payload_id) != (first.target, first.payload_id)


def test_submitted_case_is_not_retried() -> None:
    fuzzer = _fuzzer()
    assert _drain_case(fuzzer, LOGIN)[-1].params == {"submit": True}
    assert not fuzzer.requeue_interrupted()


def test_interrupted_inline_case_gives_its_share_back() -> None:
    fuzzer = _fuzzer(inline_cases_per_screen=1)
    graph = ScreenGraph()
    assert fuzzer.next_action(LOGIN, graph, inline=True) is not None
    assert fuzzer.requeue_interrupted()
    fuzzer.reset_plan()
    assert fuzzer.wants_inline(LOGIN)
    assert fuzzer.next_action(LOGIN, graph, inline=True) is not None
    fuzzer.reset_plan()
    assert not fuzzer.wants_inline(LOGIN)


def test_longest_text_is_among_the_first_two_cases_of_a_field() -> None:
    first = set()
    for seed in range(30):
        f = Fuzzer(LIBRARY, FuzzSection(), CanaryRegistry(CanaryFactory("abcdef")), seed, CAPS)
        plan = f._plan_for(NOTE)
        assert plan is not None
        ids = [spec.id for _, spec in plan.pending]
        assert "len.5001" in ids[:2]
        assert len(ids) == len(set(ids))
        first.add(ids[0])
    assert len(first) > 3  # ilk vaka tohuma göre değişir


def _payloads(fuzzer: Fuzzer, screen: ScreenState) -> list[tuple[str | None, str | None]]:
    """Fuzzer boşa düşene kadar gönderilen (alan, payload) çiftleri; keşfe bırakılan sıralar atlanır."""
    out: list[tuple[str | None, str | None]] = []
    idle = 0
    while idle <= EXPLORE_SLICE:
        steps = _drain_case(fuzzer, screen)
        idle = 0 if steps else idle + 1
        if not steps:
            continue
        assert steps[0].target is not None
        out.append((steps[0].target.resource_id, steps[0].payload_id))
        assert len(out) < 500
    return out


def test_rest_of_the_library_is_tried_when_every_form_is_done() -> None:
    first_round = []
    probe = _fuzzer()
    while probe.has_work(LOGIN):
        step = _drain_case(probe, LOGIN)[0]
        first_round.append((step.target.resource_id, step.payload_id))  # type: ignore[union-attr]
    sent = _payloads(_fuzzer(), LOGIN)
    assert sent[: len(first_round)] == first_round  # ilk tur değişmez
    assert len(sent) == len(set(sent))  # hiçbir değer iki kez denenmez
    categories = FuzzSection().categories
    for rid, kind in (("p:id/email", "email"), ("p:id/password", "password")):
        assert {p for r, p in sent if r == rid} == {s.id for s in LIBRARY.ui_candidates(kind, categories)}


def test_second_round_leaves_time_to_explore_between_its_slices() -> None:
    fuzzer = _fuzzer()
    while fuzzer.has_work(LOGIN):
        _drain_case(fuzzer, LOGIN)
    turns = [bool(_drain_case(fuzzer, LOGIN)) for _ in range(FORM_SLICE + EXPLORE_SLICE + 1)]
    assert turns == [True] * FORM_SLICE + [False] * EXPLORE_SLICE + [True]


def test_form_found_while_exploring_does_not_wait_for_the_next_slice() -> None:
    fuzzer = _fuzzer()
    while fuzzer.has_work(LOGIN):
        _drain_case(fuzzer, LOGIN)
    for _ in range(FORM_SLICE):
        assert _drain_case(fuzzer, LOGIN)
    assert _drain_case(fuzzer, LOGIN) == []
    assert _drain_case(
        fuzzer, _screen("s:note", _el("note", editable=True, y=100), _el("save", text="Kaydet", y=200))
    )


def test_second_round_waits_for_forms_that_still_have_cases() -> None:
    fuzzer = _fuzzer()
    other = _screen("s:note", _el("note", editable=True, y=100), _el("save", text="Kaydet", y=200))
    assert fuzzer.has_work(other)
    while fuzzer.has_work(LOGIN):
        _drain_case(fuzzer, LOGIN)
    for _ in range(SECOND_ROUND_PATIENCE - 1):
        assert _drain_case(fuzzer, LOGIN) == []  # not formu bekliyor, keşif yolunu bulabilir
    assert _drain_case(fuzzer, LOGIN)  # bulunamadı: sonsuza kadar beklenmez
    assert fuzzer.has_work(other)  # form bulunursa denemeleri durur


def test_second_round_does_not_wait_for_a_form_that_cannot_be_reached() -> None:
    fuzzer = _fuzzer()
    other = _screen("s:note", _el("note", editable=True, y=100), _el("save", text="Kaydet", y=200))
    assert fuzzer.has_work(other)
    while fuzzer.has_work(LOGIN):
        _drain_case(fuzzer, LOGIN)
    fuzzer.goal_failures["s:note"] = 2
    assert _drain_case(fuzzer, LOGIN)


def test_second_round_is_not_used_for_inline_cases_and_respects_a_closed_dictionary() -> None:
    fuzzer = _fuzzer(max_dictionary_per_field=0)
    fuzzer.dictionary = tuple(dictionary([InputConstant(value="gizli-kod", source="dex")]))
    while fuzzer.has_work(LOGIN):
        _drain_case(fuzzer, LOGIN)
    assert fuzzer.next_action(LOGIN, ScreenGraph(), inline=True) is None
    assert not [p for _, p in _payloads(fuzzer, LOGIN) if p and p.startswith("app.")]


REGISTER = _screen(
    "s:register",
    _el("email", editable=True, hint="E-posta", y=100),
    _el("old_password", editable=True, password=True, y=200),
    _el("new_password", editable=True, password=True, y=300),
    _el("password_confirmation", editable=True, password=True, y=400),
    _el("register_button", text="Kayıt ol", y=500),
)


def _typed(steps: list[Action]) -> dict[str, str | None]:
    return {
        (s.target.resource_id or "").removeprefix("p:id/"): s.payload
        for s in steps
        if s.type is ActionType.INPUT_TEXT and s.target is not None
    }


def test_confirmation_field_gets_the_value_of_the_field_it_repeats() -> None:
    """KeePassDX: her vakada "The passwords do not match" görüldü, kasa hiç oluşturulamadı."""
    fuzzer = _fuzzer()
    cases = []
    while fuzzer.plans.get("s:register") is None or fuzzer.plans["s:register"].pending:
        cases.append(_drain_case(fuzzer, REGISTER))
    matching = [t for t in map(_typed, cases) if t["new_password"] == t["password_confirmation"]]
    assert len(matching) == len(cases) - 1
    assert all(t["old_password"] != t["new_password"] for t in matching)
    # Uymayan tekrar yalnız bir kez, formun son vakası olarak denenir.
    assert _typed(cases[-1])["new_password"] != _typed(cases[-1])["password_confirmation"]
    assert cases[-1][0].target is not None
    assert cases[-1][0].target.resource_id == "p:id/password_confirmation"


def test_repeated_value_is_one_canary_and_one_payload() -> None:
    fuzzer = _fuzzer()
    first = _drain_case(fuzzer, REGISTER)
    repeated = next(s for s in first if s.params.get("repeats"))
    original = next(s for s in first if s.payload == repeated.payload and s is not repeated)
    assert repeated.payload_id == original.payload_id  # kısaltılmış uzun değer replay'de yeniden üretilir
    assert repeated.params.get("canary") == original.params.get("canary")
    result = ActionResult(action_id="A1", ok=True, started_at=0, ended_at=0)
    for step in (original, repeated):
        fuzzer.on_result(step, result)
    assert fuzzer.payloads_sent == {original.payload_id: 1}


def test_confirmation_without_an_original_is_an_ordinary_field() -> None:
    unlock = _screen("s:unlock", _el("verify_password", editable=True, password=True, y=100))
    assert [f.repeats for f in _fuzzer().fields(unlock)] == [None]


def test_confirmation_is_recognised_by_its_label_or_hint() -> None:
    def repeats(second: UIElement, *more: UIElement) -> bool:
        screen = _screen("s:x", _el("a", editable=True, password=True, y=100), second, *more)
        return _fuzzer().fields(screen)[1].repeats is not None

    assert repeats(_el("b", editable=True, password=True, hint="Şifre (Tekrar)", y=300))
    assert repeats(_el("b", editable=True, password=True, hint="Re-enter password", y=300))
    assert repeats(_el("b", editable=True, password=True, y=300), _el("l", text="Parolayı doğrulayın", y=215))
    assert not repeats(_el("b", editable=True, password=True, hint="Yeni şifre", y=300))
    assert not repeats(_el("confirm_code", editable=True, hint="Onay kodu", y=300))


def _through_a_game() -> tuple[Fuzzer, ScreenGraph, ScreenState, ScreenState, ScreenState]:
    """Menü → oyun (ağaçsız) → "Type" → form; form keşifte görülmüş, vakaları bekliyor."""
    menu = _screen("s:menu", _el("mines", text="Mines"))
    game = _screen("img:board", _el("type", text="Type")).model_copy(update={"tree_available": False})
    other = _screen("img:other", _el("type2", text="Tür")).model_copy(update={"tree_available": False})
    graph = ScreenGraph()
    for source, target in ((menu, "img:board"), (game, "s:login")):
        tap = Action(
            action_id="A",
            type=ActionType.TAP,
            target=source.elements[0].locator,
            origin="explorer",
            screen_hash_before=source.screen_hash,
        )
        graph.record(source.screen_hash, tap, target)
    fuzzer = _fuzzer()
    assert fuzzer.has_work(LOGIN)
    return fuzzer, graph, menu, game, other


def test_route_to_a_form_continues_across_a_game_screen() -> None:
    fuzzer, graph, menu, game, _ = _through_a_game()
    first = fuzzer.next_action(menu, graph)
    assert first is not None
    assert first.target == menu.elements[0].locator
    second = fuzzer.next_action(game, graph)
    assert second is not None
    assert second.target == game.elements[0].locator
    form = fuzzer.next_action(LOGIN, graph)
    assert form is not None
    assert form.type is ActionType.INPUT_TEXT
    assert fuzzer.goal_failures == {}
    assert fuzzer.next_action(game, graph) is None  # yol bitti: oyun ekranı keşfe kalır


def test_route_that_ends_in_another_game_is_given_up() -> None:
    fuzzer, graph, menu, _, other = _through_a_game()
    for _ in range(2):
        assert fuzzer.next_action(menu, graph) is not None
        assert fuzzer.next_action(other, graph) is None
    assert fuzzer.goal_failures == {"s:login": 2}
    assert fuzzer.next_action(menu, graph) is None


def _compose_dialog(create_enabled: bool) -> ScreenState:
    """Study Tracker'ın "ilk projeyi oluştur" penceresi: düğmelerin kimliği yok, yazısı içlerinde."""

    def node(path: str, x: int, y: int, **kw: object) -> UIElement:
        locator = Locator(
            class_name="android.view.View",
            structural_path=path,
            bounds=Bounds(x1=x, y1=y, x2=x + 150, y2=y + 100),
        )
        return UIElement(element_id=path, element_type="button", locator=locator, bounds=locator.bounds, **kw)

    return _screen(
        "s:dialog",
        node("0/1", 183, 1120, editable=True, clickable=True),
        node("0/2", 524, 1352, clickable=True),
        node("0/2/0", 560, 1380, text="取消"),
        node("0/3", 697, 1352, clickable=True, enabled=create_enabled),
        node("0/3/0", 760, 1380, text="创建"),
    )


def test_button_enabled_by_typing_is_the_submit() -> None:
    """(ADR 0071) "Oluştur" yazınca açılıyor; düğme yazmadan önce seçildiği için hep "İptal"e basılıyordu."""
    fuzzer = _fuzzer()
    closed, opened = _compose_dialog(False), _compose_dialog(True)
    for _ in range(2):  # alan dolu kalınca düğme ikinci vakada baştan açıktır
        first = fuzzer.next_action(closed, ScreenGraph())
        assert first is not None
        assert first.type is ActionType.INPUT_TEXT
        submit = fuzzer.next_action(opened, ScreenGraph())
        assert submit is not None
        assert submit.target is not None
        assert (submit.params.get("submit"), submit.target.structural_path) == (True, "0/3")
        closed = opened


def test_cancel_is_never_the_guessed_submit() -> None:
    fuzzer = _fuzzer()
    dialog = _compose_dialog(False)
    actions = [fuzzer.next_action(dialog, ScreenGraph()) for _ in range(3)]
    assert all(a is not None and a.type is ActionType.INPUT_TEXT for a in actions)
    field = _el("name", editable=True, y=100)
    assert _submitted(_screen("s:x", field, _el("b1", text="Vazgeç", y=200))) is None
    assert _submitted(_screen("s:y", field, _el("b1", text="Kapat", y=200), _el("go", text="Hesapla", y=300)))


def test_submit_hidden_by_the_keyboard_is_still_pressed() -> None:
    fuzzer = _fuzzer()
    field, save = _el("name", editable=True, y=100), _el("save", text="Kaydet", y=900)
    fuzzer.next_action(_screen("s:k", field, save), ScreenGraph())
    covered = _screen("s:k", field, save).model_copy(
        update={"elements": (field, _el("bold", text="B", y=500))}
    )
    # Form kimliği düğmeyi içerdiği için aynı form sayılması elle sağlanır: yalnız seçim sınanıyor.
    assert fuzzer._submit_step is not None
    action = fuzzer._submit(covered, fuzzer._submit_step)
    assert action is not None
    assert action.target is not None
    assert action.target.resource_id == "p:id/save"


def test_clear_button_of_a_search_box_is_not_the_submit() -> None:
    """(ADR 0071) Exodus'ta 40 gönderimin 40'ı arama kutusunun "×" düğmesine gitti."""
    assert not is_submit(_el("search_close_btn"))
    assert not is_submit(_el("clear_search"))
    assert is_submit(_el("search_button"))
    assert is_submit(_el("b1", text="Kaydet ve kapat"))


def test_inline_budget_holds_for_a_form_without_a_submit_button() -> None:
    """Ölçüldü (kor4, Cryptomator): gönder düğmesi bulunamayınca sınıra bakılmadan yeni vaka açılıyordu;
    keşif aynı formda art arda 239 metin yazdı."""
    fuzzer = _fuzzer(inline_cases_per_screen=2)
    form = _screen("s:bare", _el("a", editable=True, y=100), _el("b", editable=True, y=200))
    graph = ScreenGraph()
    typed = 0
    while fuzzer.wants_inline(form) and typed < 50:
        action = fuzzer.next_action(form, graph, inline=True)
        if action is None:
            break
        assert action.type is ActionType.INPUT_TEXT
        typed += 1
    assert typed == 4  # iki vaka, iki alan
    assert not fuzzer.wants_inline(form)


def _inline(fuzzer: Fuzzer, screen: ScreenState) -> list[Action]:
    steps = []
    while fuzzer.wants_inline(screen) and len(steps) < 50:
        action = fuzzer.next_action(screen, ScreenGraph(), inline=True)
        assert action is not None
        steps.append(action)
    return steps


def test_form_is_submitted_with_only_valid_values_after_the_inline_cases() -> None:
    fuzzer = _fuzzer(inline_cases_per_screen=1, valid_cases_per_form=2)
    steps = _inline(fuzzer, REGISTER)
    valid = steps[5:]  # ilk vaka: 4 alan + gönder
    assert len(valid) == 10
    for case in (valid[:5], valid[5:]):
        assert all(a.payload_id and a.payload_id.startswith("valid.") for a in case[:4])
        assert case[3].payload == case[2].payload  # parola tekrarı eşiyle aynı
        assert case[4].params == {"submit": True}
    assert len(fuzzer._plan_for(REGISTER).pending) > 0  # type: ignore[union-attr]  # fuzz fazının vakaları durur


def test_valid_submission_needs_a_button_and_more_than_a_search_box() -> None:
    bare = _screen("s:bare", _el("a", editable=True, y=100))
    search = _screen(
        "s:search", _el("search", editable=True, hint="Ara", y=100), _el("go", text="Ara", y=200)
    )
    fuzzer = _fuzzer(inline_cases_per_screen=0, valid_cases_per_form=2)
    assert not fuzzer.wants_inline(bare)
    assert not fuzzer.wants_inline(search)
    assert fuzzer.wants_inline(LOGIN)


def test_valid_submission_is_tried_for_every_form_of_a_single_window_app() -> None:
    """Compose ve Flutter uygulamalarında bütün formlar aynı penceredir; sınama payı ilk formda biter."""
    fuzzer = _fuzzer(inline_cases_per_screen=1, valid_cases_per_form=1)
    one = LOGIN.model_copy(update={"window_name": ".MainActivity"})
    two = REGISTER.model_copy(update={"window_name": ".MainActivity"})
    _inline(fuzzer, one)
    assert [a.payload_id for a in _inline(fuzzer, two)][:1] == ["valid.email"]


# ---------------------------------------------------------------- klavyeye bildirilen tür (ADR 0086)
def _answer(fuzzer: Fuzzer, action: Action, **achieved: object) -> None:
    fuzzer.on_result(
        action, ActionResult(action_id="A1", ok=True, achieved=achieved, started_at=0.0, ended_at=0.0)
    )


HOURS = _screen("s:hours", _el("et_x", editable=True, y=100), _el("save", text="Kaydet", y=300))


def test_field_type_told_by_the_keyboard_replaces_the_guess() -> None:
    fuzzer = _fuzzer(max_payloads_per_field=6)
    first = fuzzer.next_action(HOURS, ScreenGraph())
    assert first is not None
    assert (first.params["field_type"], first.params["ask_keyboard"]) == ("free_text", True)
    _answer(fuzzer, first, input_type="numberDecimal", ime_action="done")
    assert fuzzer.fields(HOURS)[0].field_type == "number"
    plan = fuzzer.plans["s:hours"]
    numeric = {p.id for p in LIBRARY.ui_candidates("number", fuzzer.config.categories)}
    assert plan.pending
    assert {spec.id for _, spec in plan.pending} <= numeric
    fuzzer.next_action(HOURS, ScreenGraph())  # gönder
    second = fuzzer.next_action(HOURS, ScreenGraph())
    assert second is not None
    assert "ask_keyboard" not in second.params  # alan başına bir kez sorulur
    assert second.params["field_type"] == "number"


def test_plain_text_keyboard_keeps_the_guess_and_password_is_not_asked() -> None:
    fuzzer = _fuzzer()
    steps = _drain_case(fuzzer, LOGIN)
    asked = {a.target.resource_id for a in steps if a.target is not None and a.params.get("ask_keyboard")}
    assert asked == {"p:id/email"}
    _answer(
        fuzzer, next(a for a in steps if a.params.get("ask_keyboard")), input_type="text", ime_action="next"
    )
    assert fuzzer.fields(LOGIN)[0].field_type == "email"


def test_field_without_a_stable_id_is_known_on_the_next_state_of_the_screen() -> None:
    def compose(h: str) -> ScreenState:
        plain = _el("0/1", editable=True, hint="Süre", y=100)
        return _screen(
            h, plain.model_copy(update={"locator": plain.locator.model_copy(update={"resource_id": None})})
        )

    fuzzer = _fuzzer()
    first = fuzzer.next_action(compose("s:1").model_copy(update={"window_name": "W"}), ScreenGraph())
    assert first is not None
    _answer(fuzzer, first, input_type="number", ime_action="done")
    later = compose("s:2").model_copy(update={"window_name": "W"})
    assert fuzzer.fields(later)[0].field_type == "number"


SEARCH = _screen("s:search", _el("query_box", editable=True, y=100), _el("tab_queue", text="Kuyruk", y=900))


def test_send_key_of_the_keyboard_is_used_before_guessing_a_button() -> None:
    fuzzer = _fuzzer(max_payloads_per_field=8)
    first = fuzzer.next_action(SEARCH, ScreenGraph())
    assert first is not None
    _answer(fuzzer, first, input_type="text", ime_action="search")
    sent = fuzzer.next_action(SEARCH, ScreenGraph())
    assert sent is not None
    assert (sent.type, sent.params["submit"]) == (ActionType.KEY, True)
    assert sent.target is not None
    assert sent.target.resource_id == "p:id/query_box"


def test_send_key_without_effect_gives_way_to_the_button() -> None:
    fuzzer = _fuzzer(max_payloads_per_field=8)
    kinds: list[ActionType] = []
    while len(kinds) <= ENTER_FAILURES:
        step = fuzzer.next_action(SEARCH, ScreenGraph())
        assert step is not None
        if step.params.get("ask_keyboard"):
            _answer(fuzzer, step, input_type="text", ime_action="done")
        if step.params.get("submit"):
            kinds.append(step.type)
    assert kinds == [ActionType.KEY] * ENTER_FAILURES + [ActionType.TAP]


def test_newline_key_is_not_a_submit() -> None:
    fuzzer = _fuzzer()
    note = _screen("s:note", _el("body", editable=True, y=100))
    first = fuzzer.next_action(note, ScreenGraph())
    assert first is not None
    _answer(fuzzer, first, input_type="textMultiLine", ime_action="newline")
    following = fuzzer.next_action(note, ScreenGraph())
    assert following is None or following.type is not ActionType.KEY
