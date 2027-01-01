"""Kod kuralları — TDD-2 §8.2 `STATIC-AND-CODE-001` … `013` (yalnızca `static.depth: full`).

Kurallar androguard nesneleri yerine küçük bir ara gösterim (`MethodIR`: sınıf, metot, Dalvik komutları
metin olarak) üzerinde çalışır; böylece birim testleri sentetik metotlarla yazılır ve analizör DEX'i
xref grafiği kurmadan (AnalyzeAPK'dan ~3–4 kat hızlı) tek geçişte okur. Sonuç konumu `sınıf->metot`'tur
(APK'da kaynak satırı yok). `static.ignore_packages` sınıfları IR'ye hiç alınmaz.

Sabit argüman tespiti (`const_before`) aynı metotta geriye doğru, argüman yazmacına son yazan komuta
bakar: dallanmaları izlemez, bu yüzden bu kuralların bir kısmı LIKELY/POSSIBLE güvendedir.

androguard imzadaki argümanların arasına boşluk koyar (`(Ljava/lang/String; I)V`): birden çok argüman
arayan desen boşluğu kabul etmelidir (ADR 0102).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field

from aegis.core.findings import Confidence, FindingCategory
from aegis.core.hints import StaticFinding, StaticLocation
from aegis.static.base import finding

_STRING = re.compile(r'^v\d+, "(.*)"$', re.DOTALL)
_INT = re.compile(r"^v\d+, (-?(?:0x)?[0-9a-fA-F]+)$")
_RANGE = re.compile(r"^v(\d+) \.\.\. v(\d+)$")
# İlk işleneni hedef yazmaç OLMAYAN komutlar (kaynak/argüman ya da yazmaç değiştirmeyen).
_NOT_WRITES = (
    "invoke",
    "if-",
    "return",
    "throw",
    "check-cast",
    "fill-array",
    "iput",
    "sput",
    "aput",
    "monitor",
    "packed-switch",
    "sparse-switch",
    "goto",
)
URL = re.compile(r"\bhttps?://[A-Za-z0-9.-]+(?::\d+)?(?:/[^\s\"'<>]*)?")
_SENSITIVE = re.compile(r"(?i)passw(or)?d|\bpwd\b|token|secret")
# Kimlik bilgisi olmayan "token"lar (A17 geniş tur): sözlükte arama terimi, sayfalama imleci, medya
# oturumunun bağlantı nesnesi (MediaSession.Token), iptal ve ayrıştırıcı belirteçleri.
_BENIGN_TOKEN = re.compile(
    r"(?i)(search|query|page|next|continuation|cancel(lation)?|media_?session|lexer|parser?|word)_?tokens?"
)


def _sensitive(name: str) -> bool:
    return bool(_SENSITIVE.search(_BENIGN_TOKEN.sub("", name)))


# Anahtar/alan adı biçimi ("password", "KEY_TOKEN", "auth.token"); boşluklu metin bir log mesajıdır (A17).
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]*")
# StringBuilder.append / String.concat argümanı metin olan imzalar; sayı, char, boolean enjeksiyon taşımaz.
_TEXT_ARGS = (
    "Ljava/lang/String;",
    "Ljava/lang/CharSequence;",
    "Ljava/lang/Object;",
    "Ljava/lang/StringBuffer;",
)
_EXTRA_GETTERS = re.compile(
    r"Landroid/content/Intent;->get(?:String|Int|Long|Boolean|Float|Double|Parcelable|Serializable|"
    r"StringArray|IntArray|Bundle|CharSequence)(?:Array)?(?:List)?Extra\(Ljava/lang/String;"
    r"|Landroid/os/Bundle;->get(?:String|Int|Long|Boolean|Float|Parcelable|Serializable)?\(Ljava/lang/String;"
)


@dataclass(frozen=True)
class Instr:
    op: str  # "invoke-virtual"
    out: str  # "v0, v1, Ljavax/crypto/Cipher;->getInstance(Ljava/lang/String;)Ljavax/crypto/Cipher;"

    @property
    def regs(self) -> list[str]:
        """Komutun yazmaçları (invoke için argümanlar, sırayla)."""
        head = self.out.split(", L", 1)[0] if ", L" in self.out else self.out
        m = _RANGE.match(head.strip())
        if m:
            return [f"v{i}" for i in range(int(m.group(1)), int(m.group(2)) + 1)]
        return [r.strip() for r in head.split(",") if re.fullmatch(r"\s*[vp]\d+\s*", r)]


@dataclass(frozen=True)
class MethodIR:
    cls: str  # "Lcom/x/Net;"
    name: str
    descriptor: str  # "(Ljava/lang/String;)V"
    instrs: tuple[Instr, ...]
    dex: str = "classes.dex"
    interfaces: tuple[str, ...] = ()
    superclass: str = ""

    @property
    def where(self) -> str:
        return f"{self.cls}->{self.name}{self.descriptor}"

    @property
    def java_class(self) -> str:
        return self.cls[1:-1].replace("/", ".") if self.cls.startswith("L") else self.cls


def ignored(cls: str, prefixes: Sequence[str]) -> bool:
    java = cls[1:-1].replace("/", ".") if cls.startswith("L") else cls
    return any(java.startswith(p) for p in prefixes)


def calls(m: MethodIR, target: str) -> Iterator[tuple[int, Instr]]:
    for i, ins in enumerate(m.instrs):
        if ins.op.startswith("invoke") and target in ins.out:
            yield i, ins


def const_before(m: MethodIR, index: int, reg: str) -> str | int | None:
    """`reg`'e `index`'ten önce son yazılan sabit (string/int); başka bir yazma ya da yoksa None."""
    for ins in reversed(m.instrs[:index]):
        first = ins.out.split(",", 1)[0].strip()
        if first != reg or ins.op.startswith(_NOT_WRITES):
            if ins.op.startswith("move-result") and first == reg:
                return None
            continue
        if ins.op.startswith("const-string"):
            s = _STRING.match(ins.out)
            return s.group(1) if s else None
        if ins.op.startswith("const"):
            n = _INT.match(ins.out)
            if n:
                try:
                    return int(n.group(1), 0)
                except ValueError:
                    return None
        return None
    return None


def _arg(m: MethodIR, idx: int, ins: Instr, position: int) -> str | int | None:
    regs = ins.regs
    return const_before(m, idx, regs[position]) if position < len(regs) else None


def _loc(m: MethodIR, ins: Instr | None = None) -> StaticLocation:
    return StaticLocation(file=m.dex, element=m.where, excerpt=f"{ins.op} {ins.out}"[:300] if ins else "")


_SYMMETRIC = ("AES", "DES", "DESEDE", "TRIPLEDES", "BLOWFISH", "RC2", "SM4")


def _ecb(algo: str) -> bool:
    """Simetrik blok şifre + ECB ya da mod belirtilmemiş (sağlayıcı varsayılanı ECB). `RSA/ECB/…`
    adındaki ECB anlamsızdır (RSA tek blok), bulgu değildir."""
    parts = algo.upper().split("/")
    if parts[0] not in _SYMMETRIC:
        return False
    return len(parts) == 1 or parts[1] == "ECB"


def _unsafe_concat(m: MethodIR, upto: int) -> bool:
    """SQL çağrısından önce sabit OLMAYAN bir metin birleştiriliyor mu (STATIC-AND-CODE-011).

    Sabit parçalar (`"ALTER TABLE " + TABLO`, derleyici sabitleri satır içine alır) ve sayılar
    (`append(J)`) enjeksiyon taşımaz; gerçek uygulamalarda veritabanı yükseltme kodu böyledir (A17).
    `String.format` ve `makeConcatWithConstants`'ın argümanları çözülemez: temkinli olarak sayılır."""
    if any(
        x.op.startswith("invoke") and "Landroid/database/DatabaseUtils;->" in x.out and "Escape" in x.out
        for x in m.instrs[:upto]
    ):
        return False  # sqlEscapeString / appendEscapedSQLString: birleştirilen değer kaçışlanmış
    for j, x in enumerate(m.instrs[:upto]):
        if not x.op.startswith("invoke"):
            continue
        if "Ljava/lang/StringBuilder;->append(" in x.out or "Ljava/lang/String;->concat(" in x.out:
            sig = x.out.split("->", 1)[1].split("(", 1)[1]
            regs = x.regs
            if sig.startswith(_TEXT_ARGS) and len(regs) > 1 and const_before(m, j, regs[1]) is None:
                return True
        elif "makeConcatWithConstants" in x.out or "Ljava/lang/String;->format(" in x.out:
            return True
    return False


_ALLOW_ALL = (
    "ALLOW_ALL_HOSTNAME_VERIFIER",
    "AllowAllHostnameVerifier;-><init>",
    "/NoopHostnameVerifier;->INSTANCE",
    "/NoopHostnameVerifier;-><init>",
)
_COMPARISONS = re.compile(
    r"->(?:equals|equalsIgnoreCase|contains|startsWith|endsWith|hashCode|compareTo|matches|areEqual|"
    r"contentEquals|regionMatches)\("
)


def _compared_only(m: MethodIR, index: int, reg: str) -> bool:
    """`index`'te yüklenen sabit, ilk kullanımında bir karşılaştırmaya mı gidiyor (yazmaç yeniden
    yazılmadan önce)? `hint == "password"` bir ipucu adıdır, değer anahtarı değil (A17, KeePassDX)."""
    for x in m.instrs[index + 1 :]:
        if x.op.startswith("invoke") and reg in x.regs:
            return bool(_COMPARISONS.search(x.out))
        first = x.out.split(",", 1)[0].strip()
        if first == reg and not x.op.startswith(_NOT_WRITES):
            return False
    return False


def _sensitive_names(m: MethodIR, exclude: set[str]) -> list[str]:
    """Metotta kullanılan parola/token/secret adlı anahtarlar ve alanlar (STATIC-AND-CODE-012).

    Sayılmayanlar (A17, gerçek uygulamalarda yanlış pozitif): boşluklu sabitler (log mesajının
    kendisi: "Autofill password hint") ve log etiketi. Kaynak kimliği (`R$id.password`) yalnızca
    aynı metot bir görünümün metnini de okuyorsa sayılır: `findViewById(R.id.password).text`."""
    out: list[str] = []
    reads_text = any("->getText()" in x.out for x in m.instrs if x.op.startswith("invoke"))
    for j, x in enumerate(m.instrs):
        if x.op.startswith("const-string"):
            s = _STRING.match(x.out)
            value = s.group(1) if s else ""
            if (
                value not in exclude
                and _IDENT.fullmatch(value)
                and _sensitive(value)
                and not _compared_only(m, j, x.out.split(",", 1)[0].strip())
            ):
                out.append(value)
        elif x.op.startswith(("sget", "iget")) and "->" in x.out:
            ref = x.out.rsplit(", ", 1)[-1]
            owner, member = ref.split("->", 1)
            resource = "/R$" in owner or owner.endswith("/R;")
            if resource and not (reads_text and owner.endswith("R$id;")):
                continue
            if not resource and not x.op.startswith(("sget-object", "iget-object")):
                continue  # sayı/boolean alanı değer taşımaz
            if _sensitive(member.split(" ", 1)[0]):
                out.append(ref)
    return out


_SCHEMA_HOOKS = frozenset({"onCreate", "onUpgrade", "onDowngrade", "onConfigure", "onOpen"})


def _schema_hook(m: MethodIR) -> bool:
    """SQLiteOpenHelper'ın şema metotları: girdisi veritabanı ve sürüm numaralarıdır, kullanıcı girdisi
    değil. Tablo adı/sürüm sabitlerinden kurulan DDL enjeksiyon taşımaz (A17 geniş tur)."""
    return m.name in _SCHEMA_HOOKS and m.descriptor.startswith("(Landroid/database/sqlite/SQLiteDatabase;")


_APP_FLAGS = "Landroid/content/pm/ApplicationInfo;->flags I"


def _debug_gated(m: MethodIR) -> bool:
    """Metot uygulamanın debuggable bayrağına bakıyor (`ApplicationInfo.flags & FLAG_DEBUGGABLE`):
    Cordova gibi çatılar TLS hatasını yalnızca debug derlemede yok sayar, release'te bu dal çalışmaz
    (A17 geniş tur). Alan referansı androguard çıktısındaki biçimle aranır: `ApplicationInfo;->flags I`."""
    return any(x.op.startswith("iget") and _APP_FLAGS in x.out for x in m.instrs)


_PENDING_INTENT = re.compile(
    r"Landroid/app/PendingIntent;->get(?:Activity|Broadcast|Service|ForegroundService)"
    r"\(Landroid/content/Context; ?I ?Landroid/content/Intent; ?I"
)
_FLAG_IMMUTABLE = 0x04000000
_FLAG_NO_CREATE = 0x20000000
_INTENT = "Landroid/content/Intent;->"
_IMPLICIT_INIT = re.compile(r"Intent;-><init>\((?:Ljava/lang/String;(?: ?Landroid/net/Uri;)?)?\)V")
_SETS_TARGET = re.compile(r"Landroid/content/Intent;->set(?:Class|ClassName|Component|Package)\(")
# Intent'i argüman alıp hedefini değiştirmeyen çağrılar; uygulamanın kendi yardımcısı hedef koyabilir.
_PLATFORM_CALL = re.compile(r"(?:^|, )(?:Landroid/|Ljava/|Lkotlin/jvm/internal/Intrinsics;)[^ ]*->")


def _implicit_intent(m: MethodIR, index: int, reg: str) -> bool:
    """`index`'teki çağrıya verilen Intent aynı metotta hedefsiz mi kuruldu (STATIC-AND-CODE-013)?

    Geriye doğru izlenir: kopyalar ve `setAction(...)` gibi zincirler aynı nesnedir. Kaynağı görülemeyen
    (parametre, alan, başka metodun sonucu) ya da arada hedef verilen Intent için False döner."""
    for j in range(index - 1, -1, -1):
        x = m.instrs[j]
        if x.op.startswith("invoke"):
            if _SETS_TARGET.search(x.out):
                return False
            if reg not in x.regs:
                continue
            if _INTENT + "<init>(" in x.out and x.regs[0] == reg:
                return bool(_IMPLICIT_INIT.search(x.out))
            if not _PLATFORM_CALL.search(x.out):
                return False
            continue
        if x.op.startswith(_NOT_WRITES) or x.out.split(",", 1)[0].strip() != reg:
            continue
        if x.op.startswith("move-result"):
            source = m.instrs[j - 1] if j else None
            chained = source is not None and _INTENT in source.out and source.out.endswith("Intent;")
            if source is None or not chained or not source.regs:
                return False
            reg = source.regs[0]
        elif x.op.startswith("move-object"):
            reg = x.out.rsplit(",", 1)[-1].strip()
        else:
            return False
    return False


def _mutable_flags(m: MethodIR, index: int, flags: str | int | None) -> bool:
    """Bayraklar kesin olarak `FLAG_IMMUTABLE` içermiyor mu? `FLAG_NO_CREATE` yeni nesne üretmez.

    Android sürümüne göre iki bayraktan birini seçen kod (`SDK_INT >= 23 ? IMMUTABLE : 0`) güvenlidir:
    metotta dallanma ve `FLAG_IMMUTABLE` taşıyan bir sabit varsa karar verilmez."""
    if not isinstance(flags, int) or flags & (_FLAG_IMMUTABLE | _FLAG_NO_CREATE):
        return False
    before = m.instrs[:index]
    if not any(x.op.startswith(("if-", "goto", "packed-switch", "sparse-switch")) for x in before):
        return True
    for x in before:
        n = _INT.match(x.out) if x.op.startswith("const") else None
        if n and int(n.group(1), 0) & _FLAG_IMMUTABLE and not int(n.group(1), 0) & 0xFFFFFF:
            return False
    return True


def _body(m: MethodIR) -> list[str]:
    return [i.op for i in m.instrs if i.op != "nop"]


# ---------------------------------------------------------------- kurallar
@dataclass
class _Ctx:
    out: list[StaticFinding] = field(default_factory=list)

    def add(
        self,
        rule: str,
        title: str,
        desc: str,
        m: MethodIR,
        ins: Instr | None,
        conf: Confidence,
        cwe: str | None,
        masvs: str,
        category: FindingCategory = FindingCategory.STATIC_SECURITY,
    ) -> None:
        self.out.append(
            finding(
                rule,
                title,
                desc,
                _loc(m, ins),
                confidence=conf,
                category=category,
                key=m.where,
                cwe=cwe,
                masvs=masvs,
            )
        )


def evaluate(methods: Iterable[MethodIR]) -> list[StaticFinding]:
    ctx = _Ctx()
    js_enabled: list[tuple[MethodIR, Instr]] = []
    js_bridges: list[tuple[MethodIR, Instr]] = []
    for m in methods:
        body = _body(m)
        trust = m.name == "checkServerTrusted" and m.descriptor.startswith("([Ljava/security/cert/X509Cert")
        if trust and body == ["return-void"]:
            ctx.add(
                "STATIC-AND-CODE-001",
                "TrustManager her sertifikaya güveniyor",
                f"`{m.where}` gövdesi boş: sunucu sertifikası doğrulanmıyor, her MITM sertifikası "
                "kabul edilir.",
                m,
                None,
                Confidence.LIKELY,
                "CWE-295",
                "MASVS-NETWORK-1",
            )
        verifier = m.name == "verify" and (
            m.descriptor.replace(" ", "") == "(Ljava/lang/String;Ljavax/net/ssl/SSLSession;)Z"
        )
        if verifier and len(body) == 2 and body[0].startswith("const") and body[1] == "return":
            value = const_before(m, len(m.instrs) - 1, m.instrs[-1].out.strip())
            if value == 1:
                ctx.add(
                    "STATIC-AND-CODE-002",
                    "HostnameVerifier her ana bilgisayar adını kabul ediyor",
                    f"`{m.where}` her zaman `true` döndürüyor: sertifika başka bir alan adına ait "
                    "olsa da bağlantı kabul edilir.",
                    m,
                    None,
                    Confidence.LIKELY,
                    "CWE-297",
                    "MASVS-NETWORK-1",
                )
        for i, ins in enumerate(m.instrs):
            out = ins.out
            if any(name in out for name in _ALLOW_ALL):
                ctx.add(
                    "STATIC-AND-CODE-002",
                    "Her adı kabul eden HostnameVerifier kullanılıyor",
                    f"`{m.where}` ana bilgisayar adı doğrulamasını kapatıyor.",
                    m,
                    ins,
                    Confidence.LIKELY,
                    "CWE-297",
                    "MASVS-NETWORK-1",
                )
            if not ins.op.startswith("invoke"):
                continue
            if "Landroid/webkit/WebSettings;->setJavaScriptEnabled(Z)V" in out and _arg(m, i, ins, 1) == 1:
                js_enabled.append((m, ins))
            elif "Landroid/webkit/WebView;->addJavascriptInterface(" in out:
                js_bridges.append((m, ins))
            elif re.search(r"WebSettings;->setAllow(?:File|Universal)AccessFromFileURLs\(Z\)V", out):
                if _arg(m, i, ins, 1) == 1:
                    ctx.add(
                        "STATIC-AND-CODE-004",
                        "WebView file:// URL'lerinden erişime izin veriyor",
                        f"`{m.where}` `setAllow…AccessFromFileURLs(true)`: yerel bir HTML dosyası başka "
                        "dosyaları ve kökenleri okuyabilir.",
                        m,
                        ins,
                        Confidence.CONFIRMED,
                        "CWE-200",
                        "MASVS-PLATFORM-2",
                    )
            elif (
                "Landroid/webkit/SslErrorHandler;->proceed()V" in out
                and m.name == "onReceivedSslError"
                and not _debug_gated(m)
            ):
                ctx.add(
                    "STATIC-AND-CODE-005",
                    "WebView TLS hatalarını yok sayıyor",
                    f"`{m.where}` `handler.proceed()` çağırıyor: geçersiz sertifikalı sayfalar yüklenir.",
                    m,
                    ins,
                    Confidence.LIKELY,
                    "CWE-295",
                    "MASVS-NETWORK-1",
                )
            elif "Ljavax/crypto/Cipher;->getInstance(Ljava/lang/String;" in out:
                algo = _arg(m, i, ins, 0)
                if isinstance(algo, str) and _ecb(algo):
                    ctx.add(
                        "STATIC-AND-CODE-006",
                        f'ECB modunda şifreleme: Cipher.getInstance("{algo}")',
                        f"`{m.where}` `{algo}` kullanıyor (mod belirtilmezse ECB): aynı düz metin blokları "
                        "aynı şifreli bloğu verir. AES/GCM kullanın.",
                        m,
                        ins,
                        Confidence.CONFIRMED,
                        "CWE-327",
                        "MASVS-CRYPTO-1",
                    )
            elif "Ljava/security/MessageDigest;->getInstance(Ljava/lang/String;" in out:
                algo = _arg(m, i, ins, 0)
                if isinstance(algo, str) and algo.upper().replace("-", "") in {"MD5", "SHA1", "MD4", "MD2"}:
                    ctx.add(
                        "STATIC-AND-CODE-007",
                        f"Zayıf özet algoritması: {algo}",
                        f'`{m.where}` `MessageDigest.getInstance("{algo}")`: çakışmaya dayanıklı değil. '
                        "Parola/imza için kullanılıyorsa değiştirin (bütünlük denetimi için olabilir).",
                        m,
                        ins,
                        Confidence.POSSIBLE,
                        "CWE-328",
                        "MASVS-CRYPTO-1",
                    )
            elif "Ljavax/crypto/spec/IvParameterSpec;-><init>([B" in out:
                fixed = any(x.op.startswith("fill-array-data") for x in m.instrs) or any(
                    "Ljava/lang/String;->getBytes" in x.out for x in m.instrs[:i]
                )
                random = any("SecureRandom;->nextBytes" in x.out for x in m.instrs)
                if fixed and not random:
                    ctx.add(
                        "STATIC-AND-CODE-008",
                        "Sabit başlatma vektörü (IV)",
                        f"`{m.where}` IV'yi sabit bir diziden kuruyor: aynı anahtarla şifrelenen iletiler "
                        "karşılaştırılabilir. Her şifrelemede SecureRandom ile yeni IV üretin.",
                        m,
                        ins,
                        Confidence.POSSIBLE,
                        "CWE-329",
                        "MASVS-CRYPTO-1",
                    )
            elif re.search(
                r"->(?:getSharedPreferences|openFileOutput|getDir|openOrCreateDatabase)"
                r"\(Ljava/lang/String; ?I",
                out,
            ):
                mode = _arg(m, i, ins, 2)
                if isinstance(mode, int) and mode & 0x3:
                    ctx.add(
                        "STATIC-AND-CODE-009",
                        "MODE_WORLD_READABLE/WRITEABLE",
                        f"`{m.where}` dosyayı/tercihleri herkese açık modda ({mode}) açıyor: diğer "
                        "uygulamalar okuyup yazabilir (Android 7+ SecurityException).",
                        m,
                        ins,
                        Confidence.CONFIRMED,
                        "CWE-276",
                        "MASVS-STORAGE-2",
                    )
            elif "Ljava/lang/Runtime;->exec(" in out or "Ljava/lang/ProcessBuilder;-><init>(" in out:
                ctx.add(
                    "STATIC-AND-CODE-010",
                    "Kabuk komutu çalıştırılıyor",
                    f"Bilgi: `{m.where}` `Runtime.exec`/`ProcessBuilder` kullanıyor; argümanlar kullanıcı "
                    "girdisinden geliyorsa komut enjeksiyonu riski.",
                    m,
                    ins,
                    Confidence.CONFIRMED,
                    "CWE-78",
                    "MASVS-CODE-4",
                )
            elif re.search(r"Landroid/database/sqlite/SQLiteDatabase;->(?:rawQuery|execSQL)\(", out):
                if not _schema_hook(m) and _unsafe_concat(m, i):
                    ctx.add(
                        "STATIC-AND-CODE-011",
                        "SQL sorgusu string birleştirmeyle kuruluyor",
                        f"`{m.where}` `rawQuery/execSQL` çağrısından önce string birleştiriyor: SQL "
                        "enjeksiyonu riski. `?` parametreleri kullanın.",
                        m,
                        ins,
                        Confidence.POSSIBLE,
                        "CWE-89",
                        "MASVS-CODE-4",
                    )
            elif _PENDING_INTENT.search(out):
                regs = ins.regs
                if (
                    len(regs) > 3
                    and _mutable_flags(m, i, _arg(m, i, ins, 3))
                    and _implicit_intent(m, i, regs[2])
                ):
                    ctx.add(
                        "STATIC-AND-CODE-013",
                        "Değiştirilebilir ve hedefi belirsiz PendingIntent",
                        f"`{m.where}` hedefsiz bir Intent'i `FLAG_IMMUTABLE` olmadan PendingIntent "
                        "yapıyor: onu alan uygulama eksik alanları doldurup işlemi bu uygulamanın kimliğiyle "
                        "başka bir hedefe yöneltebilir. `FLAG_IMMUTABLE` ekleyin, Intent'e hedef sınıf ya da "
                        "paket verin.",
                        m,
                        ins,
                        Confidence.LIKELY,
                        "CWE-927",
                        "MASVS-PLATFORM-1",
                    )
            elif re.search(r"Landroid/util/Log;->[dvi]\(", out):
                tag = _arg(m, i, ins, 0)
                # Mesajı sabit metin olan çağrı bir değer sızdıramaz ("Autofill password hint").
                constant_message = isinstance(_arg(m, i, ins, 1), str)
                names = (
                    []
                    if constant_message
                    else _sensitive_names(m, exclude={tag} if isinstance(tag, str) else set())
                )
                if names:
                    ctx.add(
                        "STATIC-AND-CODE-012",
                        "Hassas adlı değer log'a yazılıyor olabilir",
                        f"`{m.where}` `Log.d/v/i` çağırıyor ve aynı metotta parola/token/secret adlı bir "
                        f"değer kullanılıyor ({names[0][:80]}). Dinamik canary ile doğrulanır "
                        "(PRIV-LOG-001).",
                        m,
                        ins,
                        Confidence.POSSIBLE,
                        "CWE-532",
                        "MASVS-STORAGE-2",
                        FindingCategory.PRIVACY,
                    )
    if js_enabled:
        for m, ins in js_bridges:
            ctx.add(
                "STATIC-AND-CODE-003",
                "WebView JavaScript köprüsü",
                f"`{m.where}` `addJavascriptInterface` kullanıyor ve uygulamada JavaScript açık "
                f"(`{js_enabled[0][0].where}`): WebView'a yüklenen her sayfa köprüdeki Java metotlarını "
                "çağırabilir.",
                m,
                ins,
                Confidence.LIKELY,
                "CWE-749",
                "MASVS-PLATFORM-2",
            )
    return _dedupe(ctx.out)


def _dedupe(found: list[StaticFinding]) -> list[StaticFinding]:
    seen: set[tuple[str, str]] = set()
    out = []
    for f in found:
        key = (f.candidate.rule_id, f.candidate.fingerprint_key)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


# ---------------------------------------------------------------- ipuçları ve sır kaynakları
def const_strings(m: MethodIR) -> Iterator[str]:
    for ins in m.instrs:
        if ins.op.startswith("const-string"):
            s = _STRING.match(ins.out)
            if s:
                yield s.group(1)


def urls(methods: Iterable[MethodIR]) -> list[str]:
    return sorted({u.rstrip(".,;)") for m in methods for s in const_strings(m) for u in URL.findall(s)})


_ADD_URI = "Landroid/content/UriMatcher;->addURI("


def provider_paths(methods: Iterable[MethodIR]) -> dict[str, set[str]]:
    """`UriMatcher.addURI(authority, yol, kod)` yolları. Anahtar: authority sabitse o, ayrıca çağıran sınıf
    (authority değişkenden geliyorsa provider'ın kendi sınıf adıyla eşleşir)."""
    out: dict[str, set[str]] = {}
    for m in methods:
        for i, ins in enumerate(m.instrs):
            if not ins.op.startswith("invoke") or _ADD_URI not in ins.out:
                continue
            authority, path = _arg(m, i, ins, 1), _arg(m, i, ins, 2)
            if not isinstance(path, str) or not path:
                continue
            out.setdefault(m.java_class.split("$", 1)[0], set()).add(path)
            if isinstance(authority, str) and authority:
                out.setdefault(authority, set()).add(path)
    return out


def extra_keys(methods: Iterable[MethodIR]) -> dict[str, set[str]]:
    """Java sınıf adı → `getStringExtra("x")` gibi çağrılardaki sabit anahtarlar. İç sınıflar (`A$1`)
    dış sınıfa bağlanır (bileşen adıyla eşleşsin diye)."""
    out: dict[str, set[str]] = {}
    for m in methods:
        for i, ins in enumerate(m.instrs):
            if not ins.op.startswith("invoke") or not _EXTRA_GETTERS.search(ins.out):
                continue
            key = _arg(m, i, ins, 1)
            if isinstance(key, str) and key:
                out.setdefault(m.java_class.split("$", 1)[0], set()).add(key)
    return out
