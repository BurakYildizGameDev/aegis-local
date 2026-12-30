"""A6 oracle'ları: UX-STUCK-001, UX-ERRDLG-001, çökme döngüsü (STAB-CRASH-003)."""

from __future__ import annotations

from typing import Any

import pytest

from aegis.core.events import RunEvent
from aegis.core.models import Action, ActionType
from aegis.oracles.crash import CrashOracle
from aegis.oracles.error_dialog import ErrorDialogOracle, match_error
from aegis.oracles.ui_stuck import UiStuckOracle

from .test_crash import Ctx


class RecentCtx(Ctx):
    def __init__(self, recent: list[RunEvent]) -> None:
        super().__init__()
        self.recent = recent

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]:
        return [e for e in self.recent if e.kind in kinds]


def ev(kind: str, seq: int = 1, **data: Any) -> RunEvent:
    return RunEvent(seq=seq, ts=1.0, kind=kind, data=data)


def stuck(effective: bool) -> RunEvent:
    return ev(
        "recovery", 5, reason="ui_stuck", step="back", back_effective=effective, actions=8, screen_hash="s1:k"
    )


def test_ui_stuck_only_when_back_is_ineffective() -> None:
    oracle = UiStuckOracle()
    ctx = Ctx()
    oracle.on_event(ctx, ev("screen_observed", screen_hash="s1:k", window_name=".Kiosk", is_target_app=True))
    assert oracle.on_event(ctx, stuck(True)) == []
    assert oracle.on_event(ctx, ev("recovery", reason="ui_stuck", step="restart")) == []
    [finding] = oracle.on_event(ctx, stuck(False))
    assert finding.rule_id == "UX-STUCK-001"
    assert finding.fingerprint_key == "stuck|.Kiosk"
    assert "8 aksiyonda" in finding.description


def test_ui_stuck_not_judged_on_treeless_screens() -> None:
    """A17: oyun/canvas ekranında ızgara dokunuşu ve 8×8 hash donukluğu ayırt edemiyor."""
    oracle = UiStuckOracle()
    ctx = Ctx()
    oracle.on_event(
        ctx, ev("screen_observed", screen_hash="img:00ff", window_name=".Game", is_target_app=True)
    )
    event = ev("recovery", 5, reason="ui_stuck", step="back", back_effective=False, screen_hash="img:00ff")
    assert oracle.on_event(ctx, event) == []


def test_ui_stuck_not_judged_when_tree_unavailable_without_image_hash() -> None:
    """(W9) Ekran görüntüsü özeti alınamayınca ağaçsız ekran `s:` kimliğiyle kalır (kör mod Swing)."""
    oracle = UiStuckOracle()
    ctx = Ctx()
    oracle.on_event(
        ctx,
        ev(
            "screen_observed",
            screen_hash="s:b20d",
            window_name="App",
            is_target_app=True,
            tree_available=False,
        ),
    )
    event = ev("recovery", 5, reason="ui_stuck", step="back", back_effective=False, screen_hash="s:b20d")
    assert oracle.on_event(ctx, event) == []


def test_ui_stuck_not_judged_when_only_back_was_tried() -> None:
    """A17 3. tur (Markor): tanıtım sihirbazı BACK'i yok sayar; "İleri" çalışırken ekran donuk değildir."""
    oracle = UiStuckOracle()
    ctx = Ctx()
    data = {"reason": "ui_stuck", "step": "back", "back_effective": False, "actions": 8}
    data["screen_hash"] = "s1:k"
    assert oracle.on_event(ctx, ev("recovery", 5, **data, other_actions=0, clickable=4)) == []
    # Dokunulacak öğe yoksa yalnızca BACK denenmiş olsa da donuktur; öğeler de denendiyse yine donuktur.
    assert len(oracle.on_event(ctx, ev("recovery", 6, **data, other_actions=0, clickable=0))) == 1
    other = UiStuckOracle()
    assert len(other.on_event(ctx, ev("recovery", 7, **data, other_actions=5, clickable=4))) == 1
    # A17 4. tur: ekran daha önce bir aksiyona tepki verdiyse (sayfalı tanıtım ekranı) donuk değildir.
    assert other.on_event(ctx, ev("recovery", 8, **data, other_actions=5, clickable=4, responsive=True)) == []


def test_ui_stuck_not_judged_when_actions_never_reached_the_app() -> None:
    """W9b (Joplin): Paint pencereyi örttüğü için tıklamalar gönderilmedi; ekran donuk sayılmaz."""
    data = {
        "reason": "ui_stuck",
        "step": "back",
        "back_effective": False,
        "actions": 8,
        "screen_hash": "s1:k",
    }
    covered = ev("recovery", 5, **data, other_actions=8, clickable=55, undelivered=7)
    assert UiStuckOracle().on_event(Ctx(), covered) == []
    sent = ev("recovery", 5, **data, other_actions=8, clickable=55, undelivered=0)
    assert len(UiStuckOracle().on_event(Ctx(), sent)) == 1


def test_ui_stuck_suppressed_by_recent_anr() -> None:
    anr = ev("device_event", event={"type": "anr"})
    assert UiStuckOracle().on_event(RecentCtx([anr]), stuck(False)) == []


@pytest.mark.parametrize(
    ("text", "ident"),
    [
        ("Something went wrong. Please try again.", "generic_en"),
        ("An error occurred", "generic_en"),
        ("Bir şeyler ters gitti", "generic_tr"),
        ("Beklenmeyen bir hata oluştu", "generic_tr"),
        ("null", "raw_null"),
        (" NaN ", "raw_null"),
        ("java.lang.NullPointerException: Attempt to invoke", "raw_exception"),
        ("IllegalStateException: not attached", "raw_exception"),
        ("Kaydedildi", None),
        ("Hata ayıklama modu", None),
        ("nullable alanlar", None),
        # A17 körlemesine tur: uygulamanın log ekranı (zaman damgası + düzey) hata mesajı değildir
        ("2026-12-15 16:21:14.112 ERROR: java.net.UnknownHostException: Unable to resolve host", None),
        ("12-15 16:21:14.112 E/Sync: An error occurred", None),
        ("16:21:28 [main] WARN Something went wrong", None),
        (
            "12-25 02:15:12:617 E/l(55) : Error loading bookmarks java.io.IOException: baseUrl is not set",
            None,
        ),
        ("Error at 16:21: Something went wrong", "generic_en"),
    ],
)
def test_error_patterns(text: str, ident: str | None) -> None:
    assert match_error(text) == ident


@pytest.mark.parametrize("heading", ["Frequently asked questions", "FAQ", "Sıkça Sorulan Sorular"])
def test_question_title_on_a_help_page_is_not_an_error(heading: str) -> None:
    texts = [heading, "Which model should I use?", "Something went wrong"]
    seen = ev("screen_observed", window_name=".Help", is_target_app=True, texts=texts)
    assert ErrorDialogOracle().on_event(Ctx(), seen) == []
    raw = ev("screen_observed", window_name=".Help", is_target_app=True, texts=[heading, "null"])
    assert len(ErrorDialogOracle().on_event(Ctx(), raw)) == 1  # ham değer yardım sayfasında da hatadır
    link = ev("screen_observed", window_name=".Main", is_target_app=True, texts=["Read the FAQ", texts[-1]])
    assert len(ErrorDialogOracle().on_event(Ctx(), link)) == 1  # yalnız bağlantı: yardım sayfası değil


def test_error_dialog_one_finding_per_pattern_and_target_only() -> None:
    oracle = ErrorDialogOracle()
    ctx = Ctx()
    texts = ["Bir hata oluştu", "Bilinmeyen bir hata", "Tamam"]
    findings = oracle.on_event(
        ctx, ev("screen_observed", window_name=".Main", is_target_app=True, texts=texts)
    )
    assert [f.fingerprint_key for f in findings] == ["errdlg|.Main|generic_tr"]
    foreign = ev(
        "screen_observed", window_name=".Browser", is_target_app=False, texts=["Something went wrong"]
    )
    assert oracle.on_event(ctx, foreign) == []


def test_page_not_found_after_a_made_up_link_is_correct_behaviour() -> None:
    """Kör oyun turu: aracın uydurduğu bağlantıya "Oops! This screen doesn't exist" yanıtı bulgu oldu."""

    class LinkCtx(Ctx):
        def recent_actions(self, n: int) -> list[Action]:
            return [
                Action(action_id="A1", type=ActionType.OPEN_DEEP_LINK, payload="x://y/1", origin="static")
            ]

    def found(ctx: Ctx, *texts: str) -> int:
        shown = ev("screen_observed", window_name=".Main", is_target_app=True, texts=list(texts))
        return len(ErrorDialogOracle().on_event(ctx, shown))

    page = ("Oops!", "This screen doesn't exist.")
    assert found(LinkCtx(), *page) == 0
    assert found(Ctx(), *page) == 1  # bağlantı denenmedi: uygulama kendi sayfasını bulamıyor
    assert found(LinkCtx(), "Oops!") == 1  # ne olduğunu söylemiyor
    assert found(LinkCtx(), "null", "Page not found") == 1  # ham metin yine de hata


def test_error_that_states_its_cause_is_not_reported() -> None:
    def found(*texts: str) -> int:
        shown = ev("screen_observed", window_name=".Main", is_target_app=True, texts=list(texts))
        return len(ErrorDialogOracle().on_event(Ctx(), shown))

    title = "An error occurred during a Git operation"
    assert found(title, "Git URL is not set.", "OK") == 0
    assert found("Bir hata oluştu", "Sunucu adresi ayarlanmamış.") == 0
    assert found(title, "OK") == 1
    assert found("An Error Occurred!", "You can continue using the app, but some features may not work.") == 1
    assert found("FormatException: Server URL is required.") == 1  # ham istisna adı


def test_error_dialog_marks_network_and_tls_text() -> None:
    """A17: proxy sertifikası reddi ya da kapalı ağ ham metin gösterdi; bulgu kalır, bağlam eklenir."""
    tls = "java.security.cert.CertPathValidatorException: Trust anchor for certification path not found."
    [found] = ErrorDialogOracle().on_event(
        Ctx(), ev("screen_observed", window_name=".Main", is_target_app=True, texts=[tls])
    )
    assert found.extra["network_related"] is True
    assert "ağ/TLS" in found.description
    [plain] = ErrorDialogOracle().on_event(
        Ctx(), ev("screen_observed", window_name=".Main", is_target_app=True, texts=["Something went wrong"])
    )
    assert plain.extra["network_related"] is False


def test_crash_loop_is_separate_stab_crash_003() -> None:
    oracle = CrashOracle()
    event = ev(
        "recovery",
        7,
        reason="app_died",
        step="crash_loop_detected",
        fingerprint_key="java.lang.X|a.B.c",
        launches=3,
    )
    [finding] = oracle.on_event(Ctx(), event)
    assert finding.rule_id == "STAB-CRASH-003"
    assert finding.fingerprint_key == "crash_loop|java.lang.X|a.B.c"
    assert "kalıcı bozuk durum" in finding.description
    assert oracle.on_event(Ctx(), ev("recovery", reason="app_died", step="clear_data")) == []


def test_error_naming_the_injected_argument_is_not_generic() -> None:
    """(W9) Araç geçersiz bayrakla başlattı, uygulama bayrağı adıyla reddetti: anlamlı mesaj, bulgu yok."""
    from aegis.core.models import Action, ActionType

    launch = Action(
        action_id="A5",
        type=ActionType.START_COMPONENT,
        params={"component": "argv", "kind": "argv", "args": ["-framework"]},
        origin="static",
    )
    ctx = Ctx()
    ctx.recent_actions = lambda n: [launch]  # type: ignore[method-assign]
    screen = ev(
        "screen_observed",
        window_name="Joplin",
        is_target_app=True,
        texts=["An error occurred: Unknown flag: -framework"],
    )
    assert ErrorDialogOracle().on_event(ctx, screen) == []
    # Argümanı anmayan genel hata yine bulgu.
    other = ev("screen_observed", window_name="Joplin", is_target_app=True, texts=["Something went wrong"])
    assert len(ErrorDialogOracle().on_event(ctx, other)) == 1


def test_the_apps_own_crash_screen_is_not_a_second_finding() -> None:
    """Kör tur, LibreFit: çökme bildirildikten sonra uygulama kendi hata ekranını açtı (ADR 0070)."""
    crash = ev("device_event", event={"type": "crash_managed"})
    texts = ["The application has encountered an unexpected error", "java.lang.IllegalStateException: x"]

    def shown(window: str, *words: str) -> RunEvent:
        return ev("screen_observed", window_name=window, is_target_app=True, texts=list(words))

    def found(*events: RunEvent) -> int:
        oracle = ErrorDialogOracle()
        return sum(len(oracle.on_event(Ctx(), e)) for e in events)

    main, error = shown(".Main", "Start"), shown(".Error", *texts)
    assert found(main, crash, error, error) == 0  # sonradan yeniden görülmesi de
    assert found(main, error) == 2  # çökme yok
    assert found(main, crash, main, error) == 2  # çökmenin hemen ardından değil
    assert found(main, crash, shown(".Main", *texts)) == 2  # bilinen pencere: çökme ekranı değil
    assert found(crash, shown(".Main", *texts)) == 2  # açılışta çöktü, sıradaki olağan ekran olabilir
    assert found(main, crash, shown(".Next", "Hi"), shown(".Next", *texts)) == 2


def test_crash_caught_by_the_app_is_reported_as_a_crash() -> None:
    """Ölçüldü (Read You): sistem çökme bildirmedi, rapor iki düşük şiddetli "hata metni" yazdı (ADR 0091)."""

    def shown(window: str, *words: str) -> RunEvent:
        return ev("screen_observed", window_name=window, is_target_app=True, texts=list(words))

    def found(*events: RunEvent) -> list[str]:
        oracle = ErrorDialogOracle()
        return [f.rule_id for e in events for f in oracle.on_event(Ctx(), e)]

    main = shown(".Main", "Start")
    trace = (
        "Version: 1 Stack trace: be.ceau.opml.OpmlParseException: org.xmlpull.v1.XmlPullParserException: x"
    )
    page = shown(".android.CrashReportActivity", "Oops! Something went wrong…", trace)
    assert found(main, page, page) == ["STAB-CRASH-004"]
    [finding] = ErrorDialogOracle().on_event(Ctx(), page)
    assert finding.fingerprint_key == "caught|be.ceau.opml.OpmlParseException"
    npe = "java.lang.NullPointerException: Attempt to invoke"
    german = shown(".ErrorActivity", "Absturzprotokoll", npe)
    assert found(main, german) == ["STAB-CRASH-004"]
    # Aynı istisna sistemden zaten bildirildi; araya başka ekranlar girse de ikinci bulgu yok.
    crash = ev(
        "device_event",
        event={"type": "crash_managed", "metadata": {"root_exception": "java.lang.NullPointerException"}},
    )
    assert found(main, crash, main, german, german) == []
    # Çökmeden söz etmeyen ham istisna ve bilinen pencere hata metni olarak kalır.
    assert found(main, shown(".ErrorActivity", npe)) == ["UX-ERRDLG-001"]
    assert found(main, shown(".Main", "Crash log", npe)) == ["UX-ERRDLG-001"]
    assert found(main, shown(".CrashReportActivity", "No reports")) == []
