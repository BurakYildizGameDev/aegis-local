"""Bellek dökümünden kapatılmış Activity'leri tutanlar — ADR 0061 (PERF-MEM-002'nin kanıtı).

`dumpsys meminfo` yalnız sayı verir: kapatılmış ama bellekte duran Activity uygulamanın sızıntısı da olabilir,
Android'in kendi hatası ya da henüz toplanmamış çöp de. Kör oyun turunda dört uygulamadan ikisinin uyarısı
bu yüzden yanlıştı. Döküm (`am dumpheap`, HPROF 1.0.3) kökten Activity'ye giden güçlü başvuruları gösterir.

Yolda uygulamanın (ya da içindeki kütüphanelerin) bir nesnesi varsa sızıntı uygulamanındır; yalnız Android
sınıflarından geçiyorsa değildir. Kapatılmış ekranın kendi görünümleri (View) uygulama nesnesi sayılmaz.
"""

from __future__ import annotations

import struct
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field

_PLATFORM = ("android.", "com.android.", "java.", "javax.", "dalvik.", "libcore.", "sun.", "jdk.", "[")
_SIZES = {2: 4, 4: 1, 5: 2, 6: 4, 7: 8, 8: 1, 9: 2, 10: 4, 11: 8}
_OBJECT, _BOOLEAN = 2, 4
# kök kaydı → kimlikten sonraki bayt sayısı
_ROOTS = {
    **{0xFF: 0, 0x01: 4, 0x02: 8, 0x03: 8, 0x04: 4, 0x05: 0, 0x06: 4, 0x07: 0, 0x08: 8},
    **{0x89: 0, 0x8A: 0, 0x8B: 0, 0x8C: 0, 0x8D: 0, 0x8E: 8, 0x90: 0},
}
# Sonlandırılmayı bekleyen, erişilemeyen ve yazı havuzundaki nesneler: tutan yok, sıradaki temizlikte gider
_NOT_HOLDING = frozenset({0x89, 0x8A, 0x8B, 0x8C, 0x90})
_REFERENCE = "java.lang.ref.Reference"
_FINALIZER = "java.lang.ref.FinalizerReference"
_ACTIVITY, _VIEW = "android.app.Activity", "android.view.View"


class HeapError(ValueError):
    """Döküm okunamadı (yarım, bozuk ya da beklenmeyen biçim)."""


@dataclass(frozen=True)
class HeldActivity:
    activity: str
    by_app: bool
    path: tuple[str, ...]  # tutandan ekrana: "com.x.Prefs.listeners", "java.lang.Object[]", …


@dataclass
class _Class:
    name: str
    parent: int
    loader: int
    statics: list[tuple[str, int]]
    own_fields: list[tuple[str, int]]  # (ad, tür)
    refs: list[tuple[int, str]] = field(default_factory=list)  # üst sınıflarla birlikte (yer, ad)
    lineage: frozenset[str] = frozenset()
    destroyed_at: int | None = None


class _Heap:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.classes: dict[int, _Class] = {}
        self.instances: dict[int, tuple[int, int]] = {}  # nesne → (sınıf, verinin yeri)
        self.arrays: dict[int, tuple[int, int, int]] = {}  # nesne → (sınıf, öğe sayısı, yer)
        self.roots: list[int] = []
        self._names: dict[int, str] = {}
        self._strings: dict[int, bytes] = {}
        end = data.find(b"\0", 0, 64)
        if not data.startswith(b"JAVA PROFILE") or end < 0:
            raise HeapError("HPROF değil")
        if struct.unpack_from(">I", data, end + 1)[0] != 4:
            raise HeapError("nesne kimliği 4 bayt değil")
        self._records(end + 13)
        for identity in self.classes:
            self._complete(identity)

    def _records(self, at: int) -> None:
        data, size = self.data, len(self.data)
        segments: list[tuple[int, int]] = []
        while at + 9 <= size:
            tag, _, length = struct.unpack_from(">BII", data, at)
            at += 9
            if at + length > size:
                raise HeapError("döküm yarım kalmış")
            if tag == 0x01:
                self._strings[struct.unpack_from(">I", data, at)[0]] = data[at + 4 : at + length]
            elif tag == 0x02:
                _, identity, _, name = struct.unpack_from(">IIII", data, at)
                self._names[identity] = self._text(name).replace("/", ".")
            elif tag in (0x0C, 0x1C):
                segments.append((at, at + length))
            at += length
        for start, end in segments:
            self._segment(start, end)

    def _text(self, identity: int) -> str:
        return self._strings.get(identity, b"?").decode("utf-8", errors="replace")

    def _segment(self, at: int, end: int) -> None:
        data = self.data
        while at < end:
            tag = data[at]
            at += 1
            if tag == 0x21:
                identity, _, kind, length = struct.unpack_from(">IIII", data, at)
                self.instances[identity] = (kind, at + 16)
                at += 16 + length
            elif tag == 0x23:
                _, _, count, element = struct.unpack_from(">IIIB", data, at)
                at += 13 + count * _SIZES[element]
            elif tag == 0x22:
                identity, _, count, kind = struct.unpack_from(">IIII", data, at)
                self.arrays[identity] = (kind, count, at + 16)
                at += 16 + count * 4
            elif tag == 0x20:
                at = self._class(at)
            elif tag == 0xFE:
                at += 8
            elif tag == 0xC3:
                at += 13
            elif tag in _ROOTS:
                if tag not in _NOT_HOLDING:
                    self.roots.append(struct.unpack_from(">I", data, at)[0])
                at += 4 + _ROOTS[tag]
            else:
                raise HeapError(f"bilinmeyen kayıt 0x{tag:02x}")

    def _class(self, at: int) -> int:
        data = self.data
        identity, _, parent, loader = struct.unpack_from(">IIII", data, at)
        at += 36
        (constants,) = struct.unpack_from(">H", data, at)
        at += 2
        for _ in range(constants):
            at += 3 + _SIZES[data[at + 2]]
        count = int(struct.unpack_from(">H", data, at)[0])
        at += 2
        statics: list[tuple[str, int]] = []
        for _ in range(count):
            name, kind = struct.unpack_from(">IB", data, at)
            if kind == _OBJECT:
                statics.append((self._text(name), struct.unpack_from(">I", data, at + 5)[0]))
            at += 5 + _SIZES[kind]
        count = int(struct.unpack_from(">H", data, at)[0])
        at += 2
        own = [struct.unpack_from(">IB", data, at + 5 * i) for i in range(count)]
        fields = [(self._text(name), kind) for name, kind in own]
        self.classes[identity] = _Class(self._names.get(identity, "?"), parent, loader, statics, fields)
        return at + 5 * count

    def _complete(self, identity: int) -> None:
        """Örneğin verisi: önce kendi alanları, sonra üst sınıfınkiler."""
        target = self.classes[identity]
        names: set[str] = set()
        at, current = 0, identity
        while (part := self.classes.get(current)) is not None and part.name not in names:
            names.add(part.name)
            for name, kind in part.own_fields:
                weak = part.name == _REFERENCE and name == "referent"
                if kind == _OBJECT and not weak and part.name != _FINALIZER:
                    target.refs.append((at, name))
                if part.name == _ACTIVITY and name == "mDestroyed" and kind == _BOOLEAN:
                    target.destroyed_at = at
                at += _SIZES[kind]
            current = part.parent
        target.lineage = frozenset(names)

    def class_of(self, identity: int) -> _Class | None:
        entry = self.instances.get(identity) or self.arrays.get(identity)
        return self.classes.get(entry[0]) if entry is not None else None

    def destroyed(self) -> dict[int, str]:
        out: dict[int, str] = {}
        for identity, (kind, at) in self.instances.items():
            owner = self.classes.get(kind)
            if owner is not None and owner.destroyed_at is not None and self.data[at + owner.destroyed_at]:
                out[identity] = owner.name
        return out

    def references(self, identity: int) -> Iterator[tuple[int, str]]:
        if (instance := self.instances.get(identity)) is not None:
            owner = self.classes.get(instance[0])
            for at, name in owner.refs if owner is not None else ():
                yield struct.unpack_from(">I", self.data, instance[1] + at)[0], name
        elif (array := self.arrays.get(identity)) is not None:
            _, count, at = array
            for target in struct.unpack_from(f">{count}I", self.data, at):
                yield target, ""  # sıra yazılmaz: aynı listedeki ekranlar tek satırda toplanır
        elif (holder := self.classes.get(identity)) is not None:
            for name, target in holder.statics:
                yield target, name

    def is_app(self, identity: int) -> bool:
        kind = self.classes.get(identity) or self.class_of(identity)
        return (
            kind is not None
            and kind.name != "?"
            and not self._of_system(kind.loader)
            and not kind.name.startswith(_PLATFORM)
            and _VIEW not in kind.lineage
        )

    def _of_system(self, loader: int) -> bool:
        """Sınıfı Android mi yükledi? Ad yetmez: `$Proxy0` hangi paketten, belli değil."""
        kind = self.class_of(loader)
        return kind is not None and kind.name == "java.lang.BootClassLoader"

    def label(self, identity: int, name: str) -> str:
        kind = self.classes.get(identity) or self.class_of(identity)
        shown = kind.name if kind is not None else "?"
        return f"{shown}.{name}" if name else shown.removesuffix("[]") + "[]"


def held_activities(data: bytes) -> list[HeldActivity]:
    """Kapatılmış olduğu halde güçlü başvuruyla tutulan Activity'ler; toplanmayı bekleyenler yoktur."""
    try:
        heap = _Heap(data)
        return _held(heap)
    except (struct.error, IndexError, KeyError) as exc:
        raise HeapError(f"döküm okunamadı: {type(exc).__name__}: {exc}") from exc


def _held(heap: _Heap) -> list[HeldActivity]:
    gone = heap.destroyed()
    if not gone:
        return []
    # Durum: (nesne, yolda uygulama nesnesi görüldü mü). İkisi ayrı aranır: Android üzerinden giden kısa yol,
    # uygulamanın da tuttuğunu gizlemesin.
    Node = tuple[int, bool]
    came: dict[Node, tuple[Node, str] | None] = {}
    queue: deque[Node] = deque()
    for root in heap.roots:
        node = (root, heap.is_app(root))
        if node not in came and root not in gone:
            came[node] = None
            queue.append(node)
    while queue:
        node = queue.popleft()
        for target, name in heap.references(node[0]):
            if not target:
                continue
            closed = target in gone
            following = (target, node[1] or (not closed and heap.is_app(target)))
            if following in came or (not following[1] and (target, True) in came):
                continue
            came[following] = (node, name)
            if not closed:  # kapatılmış ekranın içinden geçilmez: onu tutan aranıyor
                queue.append(following)
    out: list[HeldActivity] = []
    for identity, activity in gone.items():
        end = next((n for n in ((identity, True), (identity, False)) if n in came), None)
        if end is None:
            continue
        path: list[str] = []
        step = came[end]
        while step is not None:
            (holder, app), name = step
            if end[1] and not app:
                break  # uygulama nesnesinden önceki Android halkaları okuyucuya bir şey söylemez
            path.append(heap.label(holder, name))
            step = came[(holder, app)]
        out.append(HeldActivity(activity, end[1], tuple(reversed(path))))
    return sorted(out, key=lambda h: (not h.by_app, h.activity, h.path))
