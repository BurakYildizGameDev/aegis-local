"""Parmak izi normalizasyonu — çıktılar SABİT (golden). Değişirse FINGERPRINT_VERSION + ADR 0013."""

from __future__ import annotations

from aegis.core.fingerprint import (
    FINGERPRINT_VERSION,
    anr_category,
    fingerprint,
    normalize_anr,
    normalize_java_frame,
    normalize_java_stack,
    normalize_native_backtrace,
    path_template,
)

JAVA_A = """FATAL EXCEPTION: main
Process: com.aegis.target, PID: 4242
java.lang.RuntimeException: Unable to start activity ComponentInfo{com.aegis.target/com.aegis.target.NoteActivity}
\tat android.app.ActivityThread.performLaunchActivity(ActivityThread.java:3782)
\tat android.app.ActivityThread.handleLaunchActivity(ActivityThread.java:3922)
Caused by: java.lang.NullPointerException: Attempt to invoke virtual method on a null object reference
\tat com.aegis.target.NoteActivity$onCreate$1.invoke(NoteActivity.kt:42)
\tat com.aegis.target.NoteActivity.access$000(NoteActivity.kt)
\tat com.aegis.target.NoteRepo$$ExternalSyntheticLambda3.run(D8$$SyntheticClass:0)
\tat com.aegis.target.NoteRepo.lambda$load$0(NoteRepo.kt:17)
\tat com.aegis.target.NoteRepo$2.run(NoteRepo.kt:20)
\tat android.os.Handler.handleCallback(Handler.java:958)
\t... 12 more
"""

# Aynı hata, farklı derleme: satır numaraları, lambda/anonim indeksleri, PID farklı.
JAVA_B = (
    JAVA_A.replace("PID: 4242", "PID: 9999")
    .replace("NoteActivity.kt:42", "NoteActivity.kt:57")
    .replace("SyntheticLambda3", "SyntheticLambda7")
    .replace("lambda$load$0", "lambda$load$4")
    .replace("NoteRepo$2", "NoteRepo$5")
    .replace("NoteRepo.kt:17", "NoteRepo.kt:99")
)

JAVA_KEY = (
    "java.lang.NullPointerException|com.aegis.target.NoteActivity$onCreate$N.invoke"
    "|com.aegis.target.NoteRepo$$ExternalSyntheticLambda.run|com.aegis.target.NoteRepo.lambda$load"
    "|com.aegis.target.NoteRepo$N.run"
)


def test_version() -> None:
    assert FINGERPRINT_VERSION == 2


def test_java_stack_golden() -> None:
    assert normalize_java_stack(JAVA_A, ["com.aegis.target"]) == JAVA_KEY


def test_java_stack_ignores_line_numbers_and_indices() -> None:
    assert normalize_java_stack(JAVA_B, ["com.aegis.target"]) == JAVA_KEY
    assert fingerprint("STAB-CRASH-001", normalize_java_stack(JAVA_A, ["com.aegis.target"])) == fingerprint(
        "STAB-CRASH-001", normalize_java_stack(JAVA_B, ["com.aegis.target"])
    )


def test_java_root_cause_is_last_caused_by() -> None:
    trace = (
        "java.lang.RuntimeException: wrap\n\tat a.b.C.x(C.java:1)\n"
        "Caused by: java.lang.IllegalStateException: mid\n\tat a.b.D.y(D.java:2)\n"
        "Caused by: java.io.IOException: root\n\t... 3 more\n"
    )
    # kök nedenin kendi frame'i yok → ilk bloğun frame'leri
    assert normalize_java_stack(trace) == "java.io.IOException|a.b.C.x"


def test_java_frames_without_app_packages_take_first_five() -> None:
    frames = "".join(f"\tat lib.pkg.C{i}.m(C.java:{i})\n" for i in range(8))
    assert normalize_java_stack("java.lang.Error\n" + frames).count("|") == 5
    # uygulama paketine ait frame yoksa ilk 5'e düşer
    assert normalize_java_stack("java.lang.Error\n" + frames, ["com.other"]).count("|") == 5


def test_java_unknown() -> None:
    assert normalize_java_stack("garbage") == "unknown"


def test_java_frame_normalization() -> None:
    assert normalize_java_frame("a.B$lambda$3.invoke") == "a.B$lambda.invoke"
    assert normalize_java_frame("a.B.access$000") is None
    assert normalize_java_frame("a.B$1$2.run") == "a.B$N$N.run"


NATIVE = """*** *** *** *** *** *** *** *** *** *** *** *** *** *** *** ***
pid: 4242, tid: 4242, name: aegis.target  >>> com.aegis.target <<<
signal 11 (SIGSEGV), code 1 (SEGV_MAPERR), fault addr 0x0
backtrace:
      #00 pc 000000000001a2b4  /data/app/~~x==/com.aegis.target-1/lib/x86_64/libnative.so (crash_me+20) (BuildId: ab12)
      #01 pc 000000000001a300  /data/app/~~x==/com.aegis.target-1/lib/x86_64/libnative.so (Java_com_aegis_target_Native_crash+48)
      #02 pc 0000000000355e9b  /apex/com.android.art/lib64/libart.so (art_quick_generic_jni_trampoline+219)
      #03 pc 0000000000123456  /system/lib64/libc.so
"""


def test_native_golden_and_offset_insensitive() -> None:
    key = "SIGSEGV|libnative.so!crash_me|libnative.so!Java_com_aegis_target_Native_crash|libart.so!art_quick_generic_jni_trampoline|libc.so!?"
    assert normalize_native_backtrace(NATIVE) == key
    shifted = NATIVE.replace("crash_me+20", "crash_me+36").replace("000000000001a2b4", "00000000000ffff0")
    assert normalize_native_backtrace(shifted) == key


def test_native_apk_embedded_library() -> None:
    """ADR 0019: base.apk!lib… (offset 0x…) frame'leri; ofset değişse de anahtar aynı."""
    text = (
        "signal 6 (SIGABRT), code -1 (SI_QUEUE), fault addr --------\n"
        "      #00 pc 0000000000061610  /apex/com.android.runtime/lib64/bionic/libc.so (abort+192) (BuildId: fa)\n"
        "      #01 pc 00000000000008e8  /data/app/~~a==/com.aegis.target-b==/base.apk!libaegisnative.so "
        "(offset 0xc28000) (Java_com_aegis_target_NativeLib_check+152) (BuildId: e8)\n"
    )
    key = "SIGABRT|libc.so!abort|libaegisnative.so!Java_com_aegis_target_NativeLib_check"
    assert normalize_native_backtrace(text) == key
    assert normalize_native_backtrace(text.replace("0xc28000", "0xd00000")) == key


def test_native_limits_and_unknowns() -> None:
    frames = "".join(f"#{i:02d} pc 00{i} /lib/libx.so (f{i}+1)\n" for i in range(9))
    assert normalize_native_backtrace(frames).split("|")[0] == "SIG?"
    assert normalize_native_backtrace(frames).count("|") == 5
    assert normalize_native_backtrace("#00 pc 01 /lib/liby.so (BuildId: ff)\n") == "SIG?|liby.so!?"


def test_anr() -> None:
    stack = '"main" prio=5 tid=1 Sleeping\n  at java.lang.Thread.sleep(Native method)\n  at com.aegis.target.SlowActivity$1.onClick(SlowActivity.kt:30)\n'
    assert normalize_anr("Input dispatching timed out (...)", stack) == (
        "input|java.lang.Thread.sleep|com.aegis.target.SlowActivity$N.onClick"
    )
    assert normalize_anr("executing service com.x/.S", "", ".MainActivity") == "service|.MainActivity"
    assert normalize_anr("whatever") == "other|?"
    assert [anr_category(r) for r in ("Broadcast of Intent", "ContentProvider not responding", "x")] == [
        "broadcast",
        "provider",
        "other",
    ]


def test_path_template() -> None:
    assert path_template("/notes/123?x=1#f") == "/notes/{id}"
    assert path_template("/u/3f2504e0-4f89-11d3-9a0c-0305e82c3301/x") == "/u/{uuid}/x"
    assert path_template("/by-mail/ayse@example.com") == "/by-mail/{email}"
    assert path_template("/blob/0123456789abcdef0123") == "/blob/{hex}"
    assert path_template("/t/aB3dE5gH7jK9mN1pQ3sT5") == "/t/{token}"
    assert path_template("/api/v1/notes-list/") == "/api/v1/notes-list/"
    assert path_template("/api/a-very-long-lowercase-slug-name") == "/api/a-very-long-lowercase-slug-name"


def test_fingerprint_golden() -> None:
    assert fingerprint("STAB-CRASH-001", "java.lang.NullPointerException|a.b.C.x") == "5681d24e876b0d89"
    assert len(fingerprint("R", "k")) == 16
    assert fingerprint("R1", "k") != fingerprint("R2", "k")


def test_suppressed_blocks_are_ignored() -> None:
    trace = (
        "java.lang.IllegalStateException: close failed\n"
        "\tat com.aegis.target.Repo.save(Repo.kt:10)\n"
        "\tSuppressed: java.io.IOException: stream closed\n"
        "\t\tat okio.Buffer.close(Buffer.kt:1)\n"
        "\t\tCaused by: java.net.SocketException: reset\n"
        "\t\t\tat java.net.Socket.close(Socket.java:5)\n"
        "Caused by: java.lang.NullPointerException: x\n"
        "\tat com.aegis.target.Repo.write(Repo.kt:20)\n"
    )
    assert (
        normalize_java_stack(trace, ["com.aegis.target"])
        == "java.lang.NullPointerException|com.aegis.target.Repo.write"
    )
    no_cause = "\n".join(trace.splitlines()[:6]) + "\n"
    assert (
        normalize_java_stack(no_cause, ["com.aegis.target"])
        == "java.lang.IllegalStateException|com.aegis.target.Repo.save"
    )


def test_r8_lambda_bridge_dropped() -> None:
    """ADR 0019: D8/R8 `$r8$lambda$<karma>` köprü frame'i anahtara girmez (gerçek T03 izi)."""
    trace = (
        "java.lang.IllegalStateException: Fragment EditorFragment{d2f44cf} not attached to a context.\n"
        "\tat androidx.fragment.app.Fragment.requireContext(Fragment.java:976)\n"
        "\tat com.aegis.target.EditorFragment.onViewCreated$lambda$2$1(EditorFragment.kt:44)\n"
        "\tat com.aegis.target.EditorFragment.$r8$lambda$QfMwsfY3TKfVsdym0rsTLQf1LOk(Unknown Source:0)\n"
        "\tat com.aegis.target.EditorFragment$$ExternalSyntheticLambda0.run(D8$$SyntheticClass:0)\n"
    )
    key = (
        "java.lang.IllegalStateException|com.aegis.target.EditorFragment.onViewCreated$lambda$N"
        "|com.aegis.target.EditorFragment$$ExternalSyntheticLambda.run"
    )
    assert normalize_java_stack(trace, ["com.aegis.target"]) == key
    assert (
        normalize_java_stack(trace.replace("QfMwsfY3TKfVsdym0rsTLQf1LOk", "Zz9-x"), ["com.aegis.target"])
        == key
    )
