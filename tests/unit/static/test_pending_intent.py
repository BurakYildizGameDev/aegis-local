"""PendingIntent (STATIC-AND-CODE-013) ve boşluklu Dalvik imza kurallarının birim testleri."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from aegis.core.config import StaticSection
from aegis.core.findings import Confidence
from aegis.core.maswe import maswe_for
from aegis.static.android_rules import code
from aegis.static.android_rules.code import Instr, MethodIR

_PI_SIG = "(Landroid/content/Context; I Landroid/content/Intent; I)Landroid/app/PendingIntent;"
_PI_BUNDLE_SIG = (
    "(Landroid/content/Context; I Landroid/content/Intent; I Landroid/os/Bundle;)Landroid/app/PendingIntent;"
)
_PI_BROADCAST = f"Landroid/app/PendingIntent;->getBroadcast{_PI_SIG}"
_INTENT_NEW = "new-instance v2, Landroid/content/Intent;"
_INTENT_ACTION_INIT = (
    'const-string v4, "com.x.CANCEL"',
    "invoke-direct v2, v4, Landroid/content/Intent;-><init>(Ljava/lang/String;)V",
)
_FLAG_UPDATE = "const/high16 v3, 134217728"
_DEFAULT_PROFILE = Path(__file__).resolve().parents[3] / "config" / "default_profile.yaml"


def method(name: str, descriptor: str, *lines: str, cls: str = "Lcom/x/A;") -> MethodIR:
    instrs: list[Instr] = []
    for line in lines:
        op, _, out = line.partition(" ")
        instrs.append(Instr(op, out))
    return MethodIR(cls=cls, name=name, descriptor=descriptor, instrs=tuple(instrs))


def rules(*methods: MethodIR) -> list[str]:
    return sorted(f.candidate.rule_id for f in code.evaluate(methods))


@pytest.mark.parametrize(
    ("factory", "sig", "regs"),
    [
        ("getActivity", _PI_SIG, "v0, v1, v2, v3"),
        ("getBroadcast", _PI_SIG, "v0, v1, v2, v3"),
        ("getService", _PI_SIG, "v0, v1, v2, v3"),
        ("getForegroundService", _PI_SIG, "v0, v1, v2, v3"),
        ("getActivity", _PI_BUNDLE_SIG, "v0, v1, v2, v3, v5"),
    ],
)
def test_pending_intent_factories_and_bundle(factory: str, sig: str, regs: str) -> None:
    m = method(
        "f",
        "()V",
        _INTENT_NEW,
        *_INTENT_ACTION_INIT,
        _FLAG_UPDATE,
        f"invoke-static {regs}, Landroid/app/PendingIntent;->{factory}{sig}",
    )
    assert rules(m) == ["STATIC-AND-CODE-013"]


@pytest.mark.parametrize(
    ("init_sig", "init_regs"),
    [
        ("()V", "v2"),
        ("(Ljava/lang/String;)V", "v2, v4"),
        ("(Ljava/lang/String; Landroid/net/Uri;)V", "v2, v4, v5"),
    ],
)
def test_pending_intent_implicit_inits(init_sig: str, init_regs: str) -> None:
    m = method(
        "f",
        "()V",
        _INTENT_NEW,
        f"invoke-direct {init_regs}, Landroid/content/Intent;-><init>{init_sig}",
        _FLAG_UPDATE,
        f"invoke-static v0, v1, v2, v3, {_PI_BROADCAST}",
    )
    assert rules(m) == ["STATIC-AND-CODE-013"]


@pytest.mark.parametrize(
    "flag_line",
    [
        "const/4 v3, 0",
        "const/high16 v3, 134217728",
        "const/high16 v3, 33554432",
    ],
)
def test_pending_intent_mutable_flags(flag_line: str) -> None:
    m = method(
        "f",
        "()V",
        _INTENT_NEW,
        *_INTENT_ACTION_INIT,
        flag_line,
        f"invoke-static v0, v1, v2, v3, {_PI_BROADCAST}",
    )
    assert rules(m) == ["STATIC-AND-CODE-013"]


@pytest.mark.parametrize(
    "lines",
    [
        (
            _INTENT_NEW,
            "invoke-direct v2, Landroid/content/Intent;-><init>()V",
            'const-string v4, "com.x.CANCEL"',
            "invoke-virtual v2, v4, "
            "Landroid/content/Intent;->setAction(Ljava/lang/String;)Landroid/content/Intent;",
            "move-result-object v5",
            _FLAG_UPDATE,
            f"invoke-static v0, v1, v5, v3, {_PI_BROADCAST}",
        ),
        (
            _INTENT_NEW,
            "invoke-direct v2, Landroid/content/Intent;-><init>()V",
            'const-string v4, "com.x.CANCEL"',
            "invoke-virtual v2, v4, "
            "Landroid/content/Intent;->setAction(Ljava/lang/String;)Landroid/content/Intent;",
            "move-result-object v5",
            'const-string v6, "k"',
            "invoke-virtual v5, v6, v4, Landroid/content/Intent;->"
            "putExtra(Ljava/lang/String; Ljava/lang/String;)Landroid/content/Intent;",
            "move-result-object v5",
            _FLAG_UPDATE,
            f"invoke-static v0, v1, v5, v3, {_PI_BROADCAST}",
        ),
        (
            _INTENT_NEW,
            *_INTENT_ACTION_INIT,
            "move-object v5, v2",
            _FLAG_UPDATE,
            f"invoke-static v0, v1, v5, v3, {_PI_BROADCAST}",
        ),
        (
            _INTENT_NEW,
            *_INTENT_ACTION_INIT,
            _FLAG_UPDATE,
            f"invoke-static/range v0 ... v3, {_PI_BROADCAST}",
        ),
    ],
)
def test_pending_intent_chained_copied_and_range(lines: tuple[str, ...]) -> None:
    assert rules(method("f", "()V", *lines)) == ["STATIC-AND-CODE-013"]


@pytest.mark.parametrize(
    ("flag_lines", "flag_reg"),
    [
        (("const/high16 v3, 67108864",), "v3"),
        (("const/high16 v3, 201326592",), "v3"),
        (("const/high16 v3, 536870912",), "v3"),
        ((_FLAG_UPDATE, "or-int/2addr v3, v6"), "v3"),
        ((), "p1"),
    ],
)
def test_pending_intent_safe_or_non_constant_flags(flag_lines: tuple[str, ...], flag_reg: str) -> None:
    m = method(
        "f",
        "(I)V",
        _INTENT_NEW,
        *_INTENT_ACTION_INIT,
        *flag_lines,
        f"invoke-static v0, v1, v2, {flag_reg}, {_PI_BROADCAST}",
    )
    assert rules(m) == []


@pytest.mark.parametrize(
    "intent_lines",
    [
        (
            _INTENT_NEW,
            "invoke-direct v2, v0, v4, "
            "Landroid/content/Intent;-><init>(Landroid/content/Context; Ljava/lang/Class;)V",
        ),
        (
            _INTENT_NEW,
            *_INTENT_ACTION_INIT,
            "invoke-virtual v2, v0, v4, Landroid/content/Intent;->"
            "setClass(Landroid/content/Context; Ljava/lang/Class;)Landroid/content/Intent;",
        ),
        (
            _INTENT_NEW,
            *_INTENT_ACTION_INIT,
            "invoke-virtual v2, v4, v5, Landroid/content/Intent;->"
            "setClassName(Ljava/lang/String; Ljava/lang/String;)Landroid/content/Intent;",
        ),
        (
            _INTENT_NEW,
            *_INTENT_ACTION_INIT,
            "invoke-virtual v2, v4, Landroid/content/Intent;->"
            "setComponent(Landroid/content/ComponentName;)Landroid/content/Intent;",
        ),
        (
            _INTENT_NEW,
            *_INTENT_ACTION_INIT,
            "invoke-virtual v2, v4, "
            "Landroid/content/Intent;->setPackage(Ljava/lang/String;)Landroid/content/Intent;",
        ),
    ],
)
def test_pending_intent_explicit_target_is_safe(intent_lines: tuple[str, ...]) -> None:
    m = method(
        "f",
        "()V",
        *intent_lines,
        _FLAG_UPDATE,
        f"invoke-static v0, v1, v2, v3, {_PI_BROADCAST}",
    )
    assert rules(m) == []


@pytest.mark.parametrize(
    ("setup_lines", "intent_reg"),
    [
        ((), "p1"),
        (("iget-object v2, v0, Lcom/x/A;->intent Landroid/content/Intent;",), "v2"),
        (
            (
                "invoke-virtual v0, Lcom/x/A;->buildIntent()Landroid/content/Intent;",
                "move-result-object v2",
            ),
            "v2",
        ),
        (
            (
                _INTENT_NEW,
                *_INTENT_ACTION_INIT,
                "invoke-static v2, Lcom/x/H;->fill(Landroid/content/Intent;)V",
            ),
            "v2",
        ),
        (
            (
                _INTENT_NEW,
                *_INTENT_ACTION_INIT,
                "invoke-static v2, Lcom/x/H;->wrap(Landroid/content/Intent;)Landroid/content/Intent;",
                "move-result-object v5",
            ),
            "v5",
        ),
    ],
)
def test_pending_intent_unknown_intent_origin_is_safe(setup_lines: tuple[str, ...], intent_reg: str) -> None:
    m = method(
        "f",
        "(Landroid/content/Intent;)V",
        *setup_lines,
        _FLAG_UPDATE,
        f"invoke-static v0, v1, {intent_reg}, v3, {_PI_BROADCAST}",
    )
    assert rules(m) == []


@pytest.mark.parametrize(
    ("branch", "expected"),
    [
        (("if-lt v5, v6, +004h",), []),
        ((), ["STATIC-AND-CODE-013"]),
    ],
)
def test_pending_intent_branch_with_immutable_flag(branch: tuple[str, ...], expected: list[str]) -> None:
    m = method(
        "f",
        "()V",
        _INTENT_NEW,
        *_INTENT_ACTION_INIT,
        *branch,
        "const/high16 v3, 67108864",
        _FLAG_UPDATE,
        f"invoke-static v0, v1, v2, v3, {_PI_BROADCAST}",
    )
    assert rules(m) == expected


def test_pending_intent_finding_fields_and_dedupe() -> None:
    call = f"invoke-static v0, v1, v2, v3, {_PI_BROADCAST}"
    m = method(
        "f",
        "()V",
        _INTENT_NEW,
        *_INTENT_ACTION_INIT,
        _FLAG_UPDATE,
        call,
        call,
    )
    found = code.evaluate([m])
    assert len(found) == 1
    candidate = found[0].candidate
    assert candidate.rule_id == "STATIC-AND-CODE-013"
    assert candidate.confidence == Confidence.LIKELY
    assert candidate.cwe == "CWE-927"
    assert candidate.masvs == "MASVS-PLATFORM-1"


@pytest.mark.parametrize("sig", ["(Ljava/lang/String; I)", "(Ljava/lang/String;I)"])
def test_shared_preferences_spaced_and_compact_signatures(sig: str) -> None:
    call = (
        "invoke-virtual v0, v1, v2, Landroid/content/Context;->"
        f"getSharedPreferences{sig}Landroid/content/SharedPreferences;"
    )
    assert rules(method("p", "()V", "const/4 v2, 1", call)) == ["STATIC-AND-CODE-009"]


@pytest.mark.parametrize(
    ("descriptor", "ret_val", "expected"),
    [
        ("(Ljava/lang/String; Ljavax/net/ssl/SSLSession;)Z", 1, ["STATIC-AND-CODE-002"]),
        ("(Ljava/lang/String; Ljavax/net/ssl/SSLSession;)Z", 0, []),
        ("(Ljava/lang/String;Ljavax/net/ssl/SSLSession;)Z", 1, ["STATIC-AND-CODE-002"]),
        ("(Ljava/lang/String;Ljavax/net/ssl/SSLSession;)Z", 0, []),
    ],
)
def test_hostname_verifier_spaced_and_compact_signatures(
    descriptor: str, ret_val: int, expected: list[str]
) -> None:
    m = method("verify", descriptor, f"const/4 v0, {ret_val}", "return v0")
    assert rules(m) == expected


def test_noop_hostname_verifier_and_ignore_packages() -> None:
    noop_cls = "Lorg/apache/http/conn/ssl/NoopHostnameVerifier;"
    m = method("f", "()V", f"sget-object v0, {noop_cls}->INSTANCE {noop_cls}")
    assert rules(m) == ["STATIC-AND-CODE-002"]
    assert code.ignored(noop_cls, StaticSection().ignore_packages)


def test_default_profile_ignore_packages_and_maswe() -> None:
    data = yaml.safe_load(_DEFAULT_PROFILE.read_text(encoding="utf-8"))
    assert data["static"]["ignore_packages"] == StaticSection().ignore_packages
    assert maswe_for("STATIC-AND-CODE-013", "android") == "MASWE-0032"
