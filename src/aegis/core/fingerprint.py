"""Bulgu parmak izi (tekilleştirme) — TDD-2 §5 "Bulgu Parmak İzi", ADR 0013.

`fingerprint(rule_id, key) = sha256(rule_id + "|" + key)[:16]`. Buradaki normalize fonksiyonlarının
ÇIKTISI değişirse eski raporlarla karşılaştırma (`aegis diff`) bozulur: değişiklik
`FINGERPRINT_VERSION` artırımı ve ADR gerektirir. Testler sabit (golden) değerlerle korunur.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

# 2: APK'ya gömülü native frame'ler + D8/R8 lambda köprüleri (ADR 0019);
# Windows .NET/native anahtarları ADR 0043 (sürüm değişmedi: yeni biçim)
FINGERPRINT_VERSION = 2
MAX_FRAMES = 5

# ---------------------------------------------------------------- Java / Kotlin
_EXC_LINE = re.compile(r"^\s*(?:Caused by:\s*)?(?P<cls>[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+)(?::|\s*$)")
_CAUSED_BY = re.compile(r"^\s*Caused by:\s*")
_FRAME = re.compile(r"^\s*at\s+(?P<frame>[\w$.<>\-]+)\s*\(")
_LAMBDA_INDEX = re.compile(r"\$lambda\$\d+")  # Foo$lambda$3 → Foo$lambda
_LAMBDA_METHOD = re.compile(r"lambda\$([\w]+?)\$\d+")  # lambda$onCreate$0 → lambda$onCreate
_SYNTHETIC_LAMBDA = re.compile(r"\$\$ExternalSyntheticLambda\d+")
_ANON_CLASS = re.compile(r"\$\d+(?=[.$]|$)")  # Foo$1.run → Foo$N.run
_ACCESSOR = re.compile(r"\.access\$\d+$")  # sentetik erişimci: frame tamamen atılır
# D8/R8 lambda köprüsü `Foo.$r8$lambda$<hash>`: hash derlemeye göre değişir, frame atılır (ADR 0019)
_R8_LAMBDA = re.compile(r"\.\$r8\$lambda\$[\w-]+$")


def normalize_java_frame(frame: str) -> str | None:
    """`com.x.Foo$1.lambda$bar$2` → `com.x.Foo$N.lambda$bar`; sentetik erişimci → None."""
    if _ACCESSOR.search(frame) or _R8_LAMBDA.search(frame):
        return None
    frame = _SYNTHETIC_LAMBDA.sub("$$ExternalSyntheticLambda", frame)
    frame = _LAMBDA_INDEX.sub("$lambda", frame)
    frame = _LAMBDA_METHOD.sub(r"lambda$\1", frame)
    return _ANON_CLASS.sub("$N", frame)


def normalize_java_stack(trace: str, app_packages: Sequence[str] = ()) -> str:
    """Yönetilen çökme anahtarı: kök neden istisna sınıfı + uygulamaya ait ilk 5 frame.

    - Kök neden = son `Caused by:` bloğu (yoksa ilk istisna satırı).
    - Kök nedenin kendi frame'leri kullanılır; o blokta frame yoksa (`... N more`) ilk bloğunkiler.
    - Satır numaraları, lambda/anonim sınıf indeksleri ve sentetik erişimciler atılır.
    - `app_packages` verildiyse önce bu paketlere ait frame'ler; hiç yoksa ilk 5 frame.
    """
    blocks: list[tuple[str, list[str]]] = []
    suppressed_indent: int | None = None
    for line in trace.splitlines():
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        # `Suppressed:` blokları (try-with-resources) ve onların içindeki satırlar anahtara girmez.
        if stripped.startswith("Suppressed:"):
            suppressed_indent = indent
            continue
        if suppressed_indent is not None:
            if indent > suppressed_indent:
                continue
            suppressed_indent = None
        frame = _FRAME.match(line)
        if frame:
            if blocks:
                normalized = normalize_java_frame(frame.group("frame"))
                if normalized is not None:
                    blocks[-1][1].append(normalized)
            continue
        exc = _EXC_LINE.match(line)
        if exc and (not blocks or _CAUSED_BY.match(line)):
            blocks.append((exc.group("cls"), []))
    if not blocks:
        return "unknown"
    root_cls, root_frames = blocks[-1]
    frames = root_frames or blocks[0][1]
    return "|".join([root_cls, *_select_frames(frames, app_packages)])


def _select_frames(frames: Sequence[str], app_packages: Sequence[str]) -> list[str]:
    if app_packages:
        own = [f for f in frames if any(f.startswith(p.rstrip(".") + ".") for p in app_packages)]
        if own:
            return own[:MAX_FRAMES]
    return list(frames[:MAX_FRAMES])


# ---------------------------------------------------------------- .NET (ADR 0043)
_DOTNET_TYPE_PAT = r"[A-Za-z_]\w*(?:`\d+)?(?:\.[A-Za-z_]\w*(?:`\d+)?)+(?:\+[A-Za-z_]\w*(?:`\d+)?)*"
_DOTNET_EXC_INFO = re.compile(rf"^\s*Exception Info:\s*(?P<cls>{_DOTNET_TYPE_PAT})(?:\[[^\]]*\])?(?::|\s*$)")
_DOTNET_BARE_EXC = re.compile(rf"^\s*(?P<cls>{_DOTNET_TYPE_PAT})(?:\[[^\]]*\])?(?::|\s*$)")
_DOTNET_INNER_LINE = re.compile(rf"^\s*--->\s*(?P<cls>{_DOTNET_TYPE_PAT})(?:\[[^\]]*\])?(?::|\s*$)")
_DOTNET_INNER_INLINE = re.compile(rf"--->\s*(?P<cls>{_DOTNET_TYPE_PAT})(?:\[[^\]]*\])?(?::|\s|$)")
_DOTNET_AGG_STOP = re.compile(r"^\s*--->\s*\(Inner Exception #\d+\)")
_DOTNET_END_INNER = re.compile(r"^\s*--- End of inner exception stack trace ---\s*$")
_DOTNET_END_ASYNC = re.compile(r"^\s*--- End of stack trace from previous location\b.*---\s*$")
_DOTNET_FRAME = re.compile(r"^\s*at\s+(?P<frame>[^(]+)\(")
_DOTNET_DROP_PREFIXES = (
    "System.Runtime.CompilerServices.",
    "System.Runtime.ExceptionServices.",
)
# Mesaj dağıtım sınırı: bunun altındaki frame'ler çökmenin yerini değil kullanıcının oraya nasıl geldiğini
# (iç içe modal pencerelerin mesaj döngüleri) anlatır; aynı çökme farklı yoldan gelince anahtar değişmesin.
# Android'de Looper.loop altının anahtara girmemesinin eşi (ADR 0043 §7).
_DOTNET_DISPATCH_BOUNDARY = (
    "System.Windows.Forms.NativeWindow.Callback",
    "System.Windows.Forms.Application.",
    "Windows.Win32.PInvoke.DispatchMessage",
    "System.Windows.Threading.Dispatcher.",
    "System.Windows.Threading.ExceptionWrapper.",
    "MS.Win32.HwndWrapper.",
    "MS.Win32.HwndSubclass.",
)
_DOTNET_LAMBDA = re.compile(r"(<[^<>]+>b__)\d+(?:_\d+)?")
_DOTNET_DISPLAY_CLASS = re.compile(r"<>c__DisplayClass\d+(?:_\d+)?")
_DOTNET_STATE_MACHINE = re.compile(r"(<[^<>]+>d__)\d+")
_DOTNET_LOCAL_FUNC = re.compile(r"(<[^<>]+>g__[^|(\s]+)\|\d+(?:_\d+)?")


def normalize_dotnet_frame(frame: str) -> str | None:
    """`.NET` frame'indeki derleyici indekslerini normalize eder; runtime köprülerini atar."""
    frame = frame.strip()
    if not frame or frame.startswith(_DOTNET_DROP_PREFIXES):
        return None
    frame = _DOTNET_DISPLAY_CLASS.sub("<>c__DisplayClassN", frame)
    frame = _DOTNET_LAMBDA.sub(r"\1N", frame)
    frame = _DOTNET_STATE_MACHINE.sub(r"\1N", frame)
    return _DOTNET_LOCAL_FUNC.sub(r"\1", frame)


def normalize_dotnet_stack(text: str, app_namespaces: Sequence[str] = ()) -> str:
    """.NET yönetilen çökme anahtarı: en içteki istisna tipi + kök bölümün ilk 5 frame'i (ADR 0043)."""
    headers: list[str] = []
    sections: list[list[str]] = [[]]
    sealed = False  # geçerli bölümde mesaj dağıtım sınırı görüldü mü
    for line in text.splitlines():
        if _DOTNET_AGG_STOP.match(line):
            break
        if _DOTNET_END_ASYNC.match(line):
            continue
        if _DOTNET_END_INNER.match(line):
            if headers:
                sections.append([])
                sealed = False
            continue
        frame_match = _DOTNET_FRAME.match(line)
        if frame_match:
            if headers and not sealed:
                if frame_match.group("frame").strip().startswith(_DOTNET_DISPATCH_BOUNDARY):
                    sealed = True
                    continue
                normalized = normalize_dotnet_frame(frame_match.group("frame"))
                if normalized is not None:
                    sections[-1].append(normalized)
            continue
        exc_match = _DOTNET_EXC_INFO.match(line) or _DOTNET_INNER_LINE.match(line)
        if exc_match is None and not headers:
            exc_match = _DOTNET_BARE_EXC.match(line)
        if exc_match is not None:
            headers.append(exc_match.group("cls"))
            rest = line[exc_match.end() :]
            for inline in _DOTNET_INNER_INLINE.finditer(rest):
                headers.append(inline.group("cls"))
    if not headers:
        return "unknown"
    root_type = headers[-1]
    frames = next((section for section in sections if section), [])
    return "|".join([root_type, *_select_frames(frames, app_namespaces)])


# ---------------------------------------------------------------- Apple (ADR 0052)
_APPLE_FRAME = re.compile(r"^\s+(?P<where>at|in) (?P<frame>\S.*?)\s*$")


def normalize_apple_stack(text: str) -> str:
    """Objective-C istisnası anahtarı: istisna adı + uygulamanın kendi ilk 5 frame'i (`at modül!işlev`);
    kendi frame'i yoksa sistemin ilk 5 frame'i (`in modül!işlev`)."""
    lines = text.splitlines()
    name = lines[0].split(":", 1)[0].strip() if lines else ""
    if not name:
        return "unknown"
    found = [(m["where"], m["frame"]) for line in lines[1:] if (m := _APPLE_FRAME.match(line))]
    own = [frame for where, frame in found if where == "at"]
    return "|".join([name, *(own or [frame for _, frame in found])[:MAX_FRAMES]])


# ---------------------------------------------------------------- Native
_SIGNAL = re.compile(r"signal\s+\d+\s+\((?P<sig>SIG\w+)\)")
_NATIVE_FRAME = re.compile(
    r"#\d+\s+pc\s+[0-9a-fA-F]+\s+(?P<module>\S+)"
    r"(?:\s+\(offset\s+0x[0-9a-fA-F]+\))?"  # APK'ya gömülü kütüphane: derlemeye göre değişen ofset
    r"(?:\s+\((?P<func>[^)]+?)(?:\+\d+)?\))?"
)


def normalize_native_backtrace(text: str) -> str:
    """Native çökme anahtarı: sinyal adı + ilk 5 `modül!fonksiyon` (adres ve offset'ler atılır)."""
    signal = _SIGNAL.search(text)
    parts = [signal.group("sig") if signal else "SIG?"]
    for match in _NATIVE_FRAME.finditer(text):
        module = match.group("module").rsplit("/", 1)[-1].rsplit("!", 1)[-1]  # base.apk!libx.so → libx.so
        func = match.group("func") or "?"
        if func.startswith("BuildId:"):
            func = "?"
        parts.append(f"{module}!{func}")
        if len(parts) > MAX_FRAMES:
            break
    return "|".join(parts)


# ---------------------------------------------------------------- ANR
def anr_category(reason: str) -> str:
    text = reason.lower()
    if "input dispatching" in text:
        return "input"
    if "broadcast" in text:
        return "broadcast"
    if "service" in text:
        return "service"
    if "contentprovider" in text or "content provider" in text:
        return "provider"
    return "other"


def normalize_anr(reason: str, main_thread_stack: str = "", activity: str | None = None) -> str:
    """ANR anahtarı: sebep kategorisi + ana thread'in ilk 5 frame'i; yoksa Activity adı."""
    frames = [
        normalized
        for line in main_thread_stack.splitlines()
        if (m := _FRAME.match(line)) and (normalized := normalize_java_frame(m.group("frame"))) is not None
    ][:MAX_FRAMES]
    tail = frames if frames else [activity or "?"]
    return "|".join([anr_category(reason), *tail])


# ---------------------------------------------------------------- URL yolu
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_EMAIL = re.compile(r"^[^@/\s]+@[^@/\s]+\.[A-Za-z]{2,}$")
_HEX16 = re.compile(r"^[0-9a-fA-F]{16,}$")
_B64URL = re.compile(r"^[A-Za-z0-9_\-]{20,}={0,2}$")


def _segment_template(segment: str) -> str:
    if not segment:
        return segment
    if segment.isdigit():
        return "{id}"
    if _UUID.match(segment):
        return "{uuid}"
    if _EMAIL.match(segment):
        return "{email}"
    if _HEX16.match(segment):
        return "{hex}"
    if (
        _B64URL.match(segment)
        and any(c.isdigit() for c in segment)
        and any(c.isupper() for c in segment)
        and any(c.islower() for c in segment)
    ):
        return "{token}"  # büyük+küçük harf+rakam karışımı: düz metin slug'ları ({token} değil) korunur
    return segment


def path_template(path: str) -> str:
    """`/notes/123/a1b2...` → `/notes/{id}/{hex}`. Sorgu dizesi atılır.

    Aynı konumda 5+ farklı değer gören segmentin `{var}` olması uç nokta haritasının işidir (A13).
    """
    path = path.split("?", 1)[0].split("#", 1)[0]
    return "/".join(_segment_template(s) for s in path.split("/"))


# ---------------------------------------------------------------- parmak izi
def fingerprint(rule_id: str, key: str) -> str:
    return hashlib.sha256(f"{rule_id}|{key}".encode()).hexdigest()[:16]
