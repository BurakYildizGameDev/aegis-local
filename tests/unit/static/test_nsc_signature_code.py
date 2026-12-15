"""NSC, imza ve kod kuralları: kural başına pozitif + negatif örnek."""

from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET

from aegis.static.android_rules import code, nsc
from aegis.static.android_rules.code import Instr, MethodIR, const_before
from aegis.static.android_rules.signature import SignatureInfo, evaluate, native_libraries

TODAY = dt.date(2026, 12, 12)


def nsc_rules(xml: str) -> tuple[dict[str, list[str]], dict[str, object]]:
    found, summary = nsc.evaluate(ET.fromstring(xml), "res/xml/nsc.xml", TODAY)
    out: dict[str, list[str]] = {}
    for f in found:
        out.setdefault(f.candidate.rule_id, []).append(f.location.element)
    return out, summary


def test_nsc_base_cleartext_and_user_ca() -> None:
    found, summary = nsc_rules(
        '<network-security-config><base-config cleartextTrafficPermitted="true"><trust-anchors>'
        '<certificates src="system"/><certificates src="user"/></trust-anchors></base-config>'
        "</network-security-config>"
    )
    assert found["STATIC-AND-NSC-001"] == ["base-config"]
    assert found["STATIC-AND-NSC-002"] == ["base-config"]
    assert summary["base_cleartext"] is True


def test_nsc_user_ca_in_debug_overrides_is_fine() -> None:
    found, summary = nsc_rules(
        '<network-security-config><base-config cleartextTrafficPermitted="false"/><debug-overrides>'
        '<trust-anchors><certificates src="user"/></trust-anchors></debug-overrides></network-security-config>'
    )
    assert found == {}
    assert summary["debug_overrides"] is True


def test_nsc_domain_configs_nested_and_pins() -> None:
    found, summary = nsc_rules(
        "<network-security-config>"
        '<domain-config cleartextTrafficPermitted="true"><domain includeSubdomains="true">lan.test</domain>'
        '<domain-config><domain>api.lan.test</domain><trust-anchors><certificates src="user"/></trust-anchors>'
        "</domain-config></domain-config>"
        '<domain-config><domain>pay.example</domain><pin-set expiration="2025-01-01"><pin digest="SHA-256">a</pin>'
        "</pin-set></domain-config>"
        '<domain-config><domain>api.example</domain><pin-set expiration="2030-01-01"><pin digest="SHA-256">b</pin>'
        "</pin-set></domain-config>"
        "</network-security-config>"
    )
    assert found["STATIC-AND-NSC-003"] == ["domain-config"]
    assert found["STATIC-AND-NSC-002"] == ["domain-config api.lan.test"]
    assert found["STATIC-AND-NSC-004-EXPIRED"] == ["pin-set pay.example"]
    assert found["STATIC-AND-NSC-004"] == ["pin-set api.example"]
    assert summary["cleartext_domains"] == ["*.lan.test"]
    assert "STATIC-AND-NSC-001" not in found


def test_signature_rules() -> None:
    debug = "Common Name: Android Debug, Organization: Android, Country: US"
    assert [
        f.candidate.rule_id for f in evaluate(SignatureInfo(True, False, False, ("CN=Release",)), False, 21)
    ] == ["STATIC-AND-SIG-001"]
    assert evaluate(SignatureInfo(True, True, False, ("CN=Release",)), False, 21) == []
    assert [
        f.candidate.rule_id for f in evaluate(SignatureInfo(False, True, False, (debug,)), False, 26)
    ] == ["STATIC-AND-SIG-002"]
    assert evaluate(SignatureInfo(False, True, False, (debug,)), True, 26) == []  # debug derlemesi


def test_native_libraries() -> None:
    found = native_libraries(["lib/x86_64/libnative.so", "lib/arm64-v8a/libnative.so", "classes.dex"])
    assert found is not None
    assert "libnative.so (arm64-v8a/x86_64)" in found.location.excerpt
    assert native_libraries(["classes.dex", "lib/readme.txt"]) is None


# ---------------------------------------------------------------- kod kuralları
def method(name: str, descriptor: str, *lines: str, cls: str = "Lcom/x/A;") -> MethodIR:
    instrs = []
    for line in lines:
        op, _, out = line.partition(" ")
        instrs.append(Instr(op, out))
    return MethodIR(cls=cls, name=name, descriptor=descriptor, instrs=tuple(instrs))


def rules(*methods: MethodIR) -> list[str]:
    return sorted(f.candidate.rule_id for f in code.evaluate(methods))


TRUST = "([Ljava/security/cert/X509Certificate;Ljava/lang/String;)V"


def test_trust_manager() -> None:
    assert rules(method("checkServerTrusted", TRUST, "return-void")) == ["STATIC-AND-CODE-001"]
    checks = method("checkServerTrusted", TRUST, "invoke-static v0, Lx;->check()V", "return-void")
    assert rules(checks) == []


def test_hostname_verifier() -> None:
    verify = "(Ljava/lang/String;Ljavax/net/ssl/SSLSession;)Z"
    assert rules(method("verify", verify, "const/4 v0, 1", "return v0")) == ["STATIC-AND-CODE-002"]
    assert rules(method("verify", verify, "const/4 v0, 0", "return v0")) == []
    allow = method(
        "f",
        "()V",
        "sget-object v0, Lorg/apache/http/conn/ssl/SSLSocketFactory;->ALLOW_ALL_HOSTNAME_VERIFIER Lx;",
    )
    assert rules(allow) == ["STATIC-AND-CODE-002"]


def test_webview_rules() -> None:
    js = method(
        "a",
        "()V",
        "const/4 v1, 1",
        "invoke-virtual v0, v1, Landroid/webkit/WebSettings;->setJavaScriptEnabled(Z)V",
    )
    bridge = method(
        "b",
        "()V",
        "invoke-virtual v0, v1, v2, Landroid/webkit/WebView;->addJavascriptInterface(Ljava/lang/Object;Ljava/lang/String;)V",
    )
    js_off = method(
        "a",
        "()V",
        "const/4 v1, 0",
        "invoke-virtual v0, v1, Landroid/webkit/WebSettings;->setJavaScriptEnabled(Z)V",
    )
    assert rules(js, bridge) == ["STATIC-AND-CODE-003"]
    assert rules(js_off, bridge) == []
    files = method(
        "c",
        "()V",
        "const/4 v2, 1",
        "invoke-virtual v0, v2, Landroid/webkit/WebSettings;->setAllowUniversalAccessFromFileURLs(Z)V",
    )
    assert rules(files) == ["STATIC-AND-CODE-004"]
    ssl = method(
        "onReceivedSslError",
        "(Landroid/webkit/WebView;Landroid/webkit/SslErrorHandler;Landroid/net/http/SslError;)V",
        "invoke-virtual v2, Landroid/webkit/SslErrorHandler;->proceed()V",
        "return-void",
    )
    assert rules(ssl) == ["STATIC-AND-CODE-005"]
    # Cordova: yalnızca uygulama debuggable ise proceed(); release'te bu dal çalışmaz (A17 geniş tur).
    # Satırlar androguard'ın gerçek çıktısı (Waistline 31101, SystemWebViewClient): alan "flags I" biçiminde.
    debug_only = method(
        "onReceivedSslError",
        "(Landroid/webkit/WebView; Landroid/webkit/SslErrorHandler; Landroid/net/http/SslError;)V",
        "invoke-virtual v1, v0, v2, Landroid/content/pm/PackageManager;->getApplicationInfo(Ljava/lang/String; I)"
        "Landroid/content/pm/ApplicationInfo;",
        "move-result-object v0",
        "iget v0, v0, Landroid/content/pm/ApplicationInfo;->flags I",
        "and-int/lit8 v0, v0, 2",
        "if-eqz v0, +006h",
        "invoke-virtual v5, Landroid/webkit/SslErrorHandler;->proceed()V",
        "return-void",
    )
    assert rules(debug_only) == []
    cancel = method(
        "onReceivedSslError", "()V", "invoke-virtual v2, Landroid/webkit/SslErrorHandler;->cancel()V"
    )
    assert rules(cancel) == []


def test_crypto_rules() -> None:
    def cipher(algo: str) -> MethodIR:
        return method(
            "e",
            "()V",
            f'const-string v0, "{algo}"',
            "invoke-static v0, Ljavax/crypto/Cipher;->getInstance(Ljava/lang/String;)Ljavax/crypto/Cipher;",
        )

    assert rules(cipher("AES")) == ["STATIC-AND-CODE-006"]
    assert rules(cipher("AES/ECB/PKCS5Padding")) == ["STATIC-AND-CODE-006"]
    assert rules(cipher("AES/GCM/NoPadding")) == []
    assert rules(cipher("DESede")) == ["STATIC-AND-CODE-006"]
    assert rules(cipher("RSA/ECB/PKCS1Padding")) == []  # RSA'da ECB adı anlamsız
    md5 = method(
        "h",
        "()V",
        'const-string v1, "MD5"',
        "invoke-static v1, Ljava/security/MessageDigest;->getInstance(Ljava/lang/String;)Ljava/security/MessageDigest;",
    )
    sha = method(
        "h",
        "()V",
        'const-string v1, "SHA-256"',
        "invoke-static v1, Ljava/security/MessageDigest;->getInstance(Ljava/lang/String;)Ljava/security/MessageDigest;",
    )
    assert rules(md5) == ["STATIC-AND-CODE-007"]
    assert rules(sha) == []
    iv = "invoke-direct v0, v1, Ljavax/crypto/spec/IvParameterSpec;-><init>([B)V"
    assert rules(method("i", "()V", "fill-array-data v1, :array_0", iv)) == ["STATIC-AND-CODE-008"]
    assert (
        rules(method("i", "()V", "invoke-virtual v2, v1, Ljava/security/SecureRandom;->nextBytes([B)V", iv))
        == []
    )


def test_world_readable_exec_sql_log() -> None:
    prefs = "invoke-virtual v0, v1, v2, Landroid/content/Context;->getSharedPreferences(Ljava/lang/String;I)Landroid/content/SharedPreferences;"
    assert rules(method("p", "()V", "const/4 v2, 1", prefs)) == ["STATIC-AND-CODE-009"]
    assert rules(method("p", "()V", "const/4 v2, 0", prefs)) == []
    assert rules(
        method(
            "x",
            "()V",
            "invoke-virtual v0, v1, Ljava/lang/Runtime;->exec(Ljava/lang/String;)Ljava/lang/Process;",
        )
    ) == ["STATIC-AND-CODE-010"]
    raw = "invoke-virtual v0, v1, v2, Landroid/database/sqlite/SQLiteDatabase;->rawQuery(Ljava/lang/String;[Ljava/lang/String;)Landroid/database/Cursor;"
    concat = "invoke-virtual v3, v4, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;"
    assert rules(method("q", "()V", concat, raw)) == ["STATIC-AND-CODE-011"]
    assert rules(method("q", "()V", 'const-string v1, "SELECT 1"', raw)) == []


def test_sql_concat_of_constants_and_numbers_is_not_injection() -> None:
    """A17: veritabanı yükseltme kodu sabit tablo/sütun adlarını birleştirir; sayısal kimlikler enjeksiyon taşımaz."""
    exec_sql = "invoke-virtual v0, v1, Landroid/database/sqlite/SQLiteDatabase;->execSQL(Ljava/lang/String;)V"
    append_s = "invoke-virtual v3, v4, Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;"
    append_j = "invoke-virtual v3, v4, v5, Ljava/lang/StringBuilder;->append(J)Ljava/lang/StringBuilder;"
    assert (
        rules(method("up", "()V", 'const-string v4, "ALTER TABLE Feeds ADD COLUMN x"', append_s, exec_sql))
        == []
    )
    assert rules(method("ids", "()V", append_j, exec_sql)) == []
    concat = "invoke-virtual v4, v2, Ljava/lang/String;->concat(Ljava/lang/String;)Ljava/lang/String;"
    assert rules(method("c", "()V", concat, exec_sql)) == ["STATIC-AND-CODE-011"]
    escape = "invoke-static v4, Landroid/database/DatabaseUtils;->sqlEscapeString(Ljava/lang/String;)Ljava/lang/String;"
    assert rules(method("e", "()V", escape, concat, exec_sql)) == []
    fmt = "invoke-static v2, v3, Ljava/lang/String;->format(Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/String;"
    assert rules(method("f", "()V", fmt, exec_sql)) == ["STATIC-AND-CODE-011"]
    # SQLiteOpenHelper şema metotları: girdi veritabanı + sürüm numarası (A17 geniş tur).
    helper = "(Landroid/database/sqlite/SQLiteDatabase;II)V"
    assert rules(method("onUpgrade", helper, concat, exec_sql)) == []
    assert rules(method("onUpgrade", "(Ljava/lang/String;)V", concat, exec_sql)) == ["STATIC-AND-CODE-011"]


def test_log_with_sensitive_key_or_field() -> None:
    log = "invoke-static v0, v1, Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I"
    field = "iget-object v1, v2, Lcom/x/Login;->password Ljava/lang/String;"
    assert rules(method("l", "()V", field, log)) == ["STATIC-AND-CODE-012"]
    assert rules(method("l", "()V", 'const-string v3, "auth_token"', log)) == ["STATIC-AND-CODE-012"]
    assert rules(method("l", "()V", 'const-string v1, "hello"', log)) == []


def test_tokens_that_are_not_credentials() -> None:
    """A17 geniş tur: sözlük uygulamasının arama terimi ve medya oturumunun Token nesnesi."""
    log = "invoke-static v0, v1, Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I"
    search = "iget-object v1, v2, Lcom/x/Dict;->searchToken Ljava/lang/String;"
    media = 'const-string v3, "data_media_session_token"'
    assert rules(method("l", "()V", search, log)) == []
    assert rules(method("l", "()V", media, log)) == []
    session = 'const-string v3, "session_token"'  # oturum belirteci kimlik bilgisidir
    assert rules(method("l", "()V", session, log)) == ["STATIC-AND-CODE-012"]


def test_log_message_tag_and_resource_id_are_not_sensitive_values() -> None:
    """A17 (KeePassDX, F-Droid): log mesajının kendisi, etiket ve görünüm kimliği hassas değer değildir."""
    log = "invoke-static v0, v1, Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I"
    message = 'const-string v1, "Autofill password hint"'
    tag = 'const-string v0, "PasswordActivity"'
    res_id = "sget v2, Lcom/x/R$id;->password I"
    res_obj = "sget-object v2, Lcom/x/R$string;->token Ljava/lang/String;"
    assert rules(method("l", "()V", message, log)) == []
    assert rules(method("l", "()V", tag, log)) == []
    assert rules(method("l", "()V", res_id, log)) == []
    assert rules(method("l", "()V", res_obj, log)) == []


def test_log_constant_message_and_compared_hint_are_not_leaks() -> None:
    """A17 (KeePassDX autofill): `hint == "password"` karşılaştırması ve sabit mesajlı Log."""
    log_dyn = "invoke-static v0, v4, Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I"
    hint = 'const-string v7, "password"'
    compare = "invoke-virtual v6, v7, Ljava/lang/String;->equals(Ljava/lang/Object;)Z"
    assert rules(method("h", "()V", hint, compare, log_dyn)) == []
    lookup = "invoke-virtual v6, v7, Landroid/os/Bundle;->getString(Ljava/lang/String;)Ljava/lang/String;"
    assert rules(method("h", "()V", hint, lookup, log_dyn)) == ["STATIC-AND-CODE-012"]
    field = "iget-object v1, v2, Lcom/x/Login;->password Ljava/lang/String;"
    msg = 'const-string v4, "Autofill hint"'
    assert rules(method("h", "()V", field, msg, log_dyn)) == []  # mesaj sabit


def test_log_of_text_read_from_sensitive_view() -> None:
    """AegisTarget T07: `findViewById(R.id.password).text` log'a yazılıyor; Kotlin yereli DEX'te adsızdır."""
    log = "invoke-static v0, v1, Landroid/util/Log;->d(Ljava/lang/String;Ljava/lang/String;)I"
    res_id = "sget v2, Lcom/x/R$id;->password I"
    get_text = "invoke-virtual v3, Landroid/widget/EditText;->getText()Landroid/text/Editable;"
    assert rules(method("l", "()V", res_id, get_text, log)) == ["STATIC-AND-CODE-012"]


def test_const_before_and_range_registers() -> None:
    m = method(
        "f",
        "()V",
        'const-string v0, "AES"',
        "move-result-object v0",
        "invoke-static v0, Lx;->g(Ljava/lang/String;)V",
    )
    assert const_before(m, 2, "v0") is None  # sonraki yazma sabiti geçersiz kılar
    assert Instr("invoke-virtual/range", "v0 ... v3, Lx;->m(IIII)V").regs == ["v0", "v1", "v2", "v3"]


def test_hints_from_code() -> None:
    m = method(
        "onCreate",
        "(Landroid/os/Bundle;)V",
        'const-string v1, "user_id"',
        "invoke-virtual v0, v1, Landroid/content/Intent;->getStringExtra(Ljava/lang/String;)Ljava/lang/String;",
        'const-string v2, "https://api.example.org/v1/notes"',
        cls="Lcom/x/DebugActivity$1;",
    )
    assert code.extra_keys([m]) == {"com.x.DebugActivity": {"user_id"}}
    assert code.urls([m]) == ["https://api.example.org/v1/notes"]
    assert code.ignored("Landroidx/core/A;", ["androidx."])
    assert not code.ignored("Lcom/x/A;", ["androidx."])
