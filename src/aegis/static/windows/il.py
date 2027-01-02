"""(W9, ADR 0047 §6) .NET fuzz sözlüğü: IL'de dizge karşılaştırmasına giren sabitler.

Android'deki DEX taramasının (ADR 0034) karşılığı. Ham `#US` dizgeleri sözlüğe girmez (mesajlar, biçim
kalıpları: gürültü); yalnız bir `ldstr` sabitinin birkaç komut içinde dizge karşılaştırmasına
(`String.Equals`, `op_Equality`, `StartsWith`, `MemoryExtensions.Contains`…) verildiği yerler alınır.
`switch` ile yazılan dizge karşılaştırmaları derleyicide `op_Equality` zinciri olarak çıkar; aynı kuralla
yakalanır.

IL çözücüsü ECMA-335 III'teki opcode tablosunu kullanır. Derleme güvenilmeyen girdidir: bozuk yöntem gövdesi
atlanır, istisna dışarı çıkmaz. `dnfile` yalnız çağrılınca içe aktarılır (`--extra windows`).
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from typing import Any

from aegis.core.hints import InputConstant
from aegis.static.android_rules.constants import usable
from aegis.static.windows.dotnet import Loaded, load

WINDOW = 4  # karşılaştırma çağrısından önce bakılan komut sayısı
MAX_METHODS = 50_000
MAX_BODY = 1 << 20

# Tek baytlı opcode → operand boyu (switch ayrı). Listede olmayan bayt geçersizdir: gövde atlanır.
_OPERAND: dict[int, int] = {
    **dict.fromkeys(range(0x00, 0x0E), 0),  # nop, break, ldarg.0–3, ldloc.0–3, stloc.0–3
    **dict.fromkeys(range(0x0E, 0x14), 1),  # ldarg.s, ldarga.s, starg.s, ldloc.s, ldloca.s, stloc.s
    **dict.fromkeys(range(0x14, 0x1F), 0),  # ldnull, ldc.i4.m1–8
    0x1F: 1,  # ldc.i4.s
    0x20: 4,  # ldc.i4
    0x21: 8,  # ldc.i8
    0x22: 4,  # ldc.r4
    0x23: 8,  # ldc.r8
    0x25: 0,  # dup
    0x26: 0,  # pop
    0x27: 4,  # jmp
    0x28: 4,  # call
    0x29: 4,  # calli
    0x2A: 0,  # ret
    **dict.fromkeys(range(0x2B, 0x38), 1),  # kısa dallanmalar (br.s … blt.un.s)
    **dict.fromkeys(range(0x38, 0x45), 4),  # uzun dallanmalar (br … blt.un)
    **dict.fromkeys(range(0x46, 0x6F), 0),  # ldind/stind, aritmetik, conv.*
    **dict.fromkeys(range(0x6F, 0x76), 4),  # callvirt, cpobj, ldobj, ldstr, newobj, castclass, isinst
    0x76: 0,  # conv.r.un
    0x79: 4,  # unbox
    0x7A: 0,  # throw
    **dict.fromkeys(range(0x7B, 0x82), 4),  # ldfld … stobj
    **dict.fromkeys(range(0x82, 0x8C), 0),  # conv.ovf.*.un
    0x8C: 4,  # box
    0x8D: 4,  # newarr
    0x8E: 0,  # ldlen
    0x8F: 4,  # ldelema
    **dict.fromkeys(range(0x90, 0xA3), 0),  # ldelem.* / stelem.*
    0xA3: 4,  # ldelem
    0xA4: 4,  # stelem
    0xA5: 4,  # unbox.any
    **dict.fromkeys(range(0xB3, 0xBB), 0),  # conv.ovf.*
    0xC2: 4,  # refanyval
    0xC3: 0,  # ckfinite
    0xC6: 4,  # mkrefany
    0xD0: 4,  # ldtoken
    **dict.fromkeys(range(0xD1, 0xDD), 0),  # conv.u2 … endfinally
    0xDD: 4,  # leave
    0xDE: 1,  # leave.s
    0xDF: 0,  # stind.i
    0xE0: 0,  # conv.u
}
# İki baytlı (0xFE xx) opcode → operand boyu.
_OPERAND_FE: dict[int, int] = {
    **dict.fromkeys(range(0x00, 0x06), 0),  # arglist, ceq, cgt, cgt.un, clt, clt.un
    0x06: 4,  # ldftn
    0x07: 4,  # ldvirtftn
    **dict.fromkeys(range(0x09, 0x0F), 2),  # ldarg, ldarga, starg, ldloc, ldloca, stloc
    0x0F: 0,  # localloc
    0x11: 0,  # endfilter
    0x12: 1,  # unaligned.
    0x13: 0,  # volatile.
    0x14: 0,  # tail.
    0x15: 4,  # initobj
    0x16: 4,  # constrained.
    0x17: 0,  # cpblk
    0x18: 0,  # initblk
    0x19: 1,  # no.
    0x1A: 0,  # rethrow
    0x1C: 4,  # sizeof
    0x1D: 0,  # refanytype
    0x1E: 0,  # readonly.
}
LDSTR = 0x72
_CALLS = (0x28, 0x6F)  # call, callvirt
SWITCH = 0x45

# Karşılaştırma yöntemleri: (tür, yöntem adı). Tür ad alanıyla birlikte.
_COMPARE: frozenset[tuple[str, str]] = frozenset(
    {
        *(
            ("System.String", m)
            for m in (
                "Equals",
                "op_Equality",
                "op_Inequality",
                "StartsWith",
                "EndsWith",
                "Contains",
                "Compare",
                "CompareOrdinal",
            )
        ),
        ("System.StringComparer", "Equals"),
        ("System.StringComparer", "Compare"),
        ("System.MemoryExtensions", "Contains"),  # C# 14: string[] üstünde Contains span'e bağlanır
        ("System.MemoryExtensions", "Equals"),
        ("System.MemoryExtensions", "SequenceEqual"),
        ("System.MemoryExtensions", "StartsWith"),
        ("System.MemoryExtensions", "EndsWith"),
        ("System.Linq.Enumerable", "Contains"),  # args.Contains("--x", StringComparer.OrdinalIgnoreCase)
        ("System.Collections.Generic.List`1", "Contains"),
        ("System.Collections.Generic.HashSet`1", "Contains"),
    }
)


def decode(code: bytes) -> list[tuple[int, int]]:
    """IL komutları: (opcode, operandın gövdedeki yeri). Bozuk gövdede boş liste.

    İki baytlı opcodlar `0xFE00 | xx` olarak döner."""
    out: list[tuple[int, int]] = []
    pos = 0
    end = len(code)
    while pos < end:
        op = code[pos]
        pos += 1
        if op == 0xFE:
            if pos >= end or code[pos] not in _OPERAND_FE:
                return []
            size = _OPERAND_FE[code[pos]]
            op = 0xFE00 | code[pos]
            pos += 1
        elif op == SWITCH:
            if pos + 4 > end:
                return []
            size = 4 + 4 * struct.unpack_from("<I", code, pos)[0]
        elif op in _OPERAND:
            size = _OPERAND[op]
        else:
            return []
        if pos + size > end:
            return []
        out.append((op, pos))
        pos += size
    return out


def compared_strings(code: bytes, resolve_string: Any, resolve_call: Any) -> Iterator[str]:
    """Bir gövdede karşılaştırma çağrısından önceki `WINDOW` komut içindeki `ldstr` sabitleri.

    `resolve_string(token) -> str | None`, `resolve_call(token) -> (tür, yöntem) | None`."""
    instructions = decode(code)
    for index, (op, arg) in enumerate(instructions):
        if op not in _CALLS:
            continue
        target = resolve_call(struct.unpack_from("<I", code, arg)[0])
        if target not in _COMPARE:
            continue
        for prev_op, prev_arg in instructions[max(0, index - WINDOW) : index]:
            if prev_op == LDSTR:
                value = resolve_string(struct.unpack_from("<I", code, prev_arg)[0])
                if value is not None:
                    yield value


def method_body(read: Any, rva: int) -> bytes | None:
    """Yöntem gövdesinin IL baytları (tiny ya da fat başlık). `read(rva, n) -> bytes`."""
    head = read(rva, 12)
    if not head:
        return None
    kind = head[0] & 0x3
    if kind == 0x2:  # tiny: üst 6 bit uzunluk
        return read(rva + 1, head[0] >> 2) or None
    if kind == 0x3 and len(head) >= 12:  # fat: başlık uzunluğu 4'lük birimle, kod uzunluğu 4. bayttan
        header_size = (struct.unpack_from("<H", head)[0] >> 12) * 4
        size = struct.unpack_from("<I", head, 4)[0]
        if header_size < 12 or size > MAX_BODY:
            return None
        return read(rva + header_size, size) or None
    return None


def _text(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def _type_name(row: Any) -> str:
    """TypeRef/TypeDef satırının tam adı; iç içe türlerde (TypeRef çözüm kapsamı) yalnız kendi adı."""
    namespace = _text(getattr(row, "TypeNamespace", ""))
    name = _text(getattr(row, "TypeName", ""))
    return f"{namespace}.{name}" if namespace else name


class _Assembly:
    """Açılmış bir dnfile derlemesinde dizge ve çağrı çözümü."""

    def __init__(self, dn: Any) -> None:
        self.dn = dn
        self.tables = dn.net.mdtables
        self.strings = getattr(dn.net, "user_strings", None)
        self.owner: dict[int, str] = {}
        typedefs = getattr(self.tables, "TypeDef", None)
        for typedef in getattr(typedefs, "rows", None) or ():
            name = _type_name(typedef)
            for ref in getattr(typedef, "MethodList", None) or ():
                self.owner[int(ref.row_index)] = name

    def string(self, token: int) -> str | None:
        if token >> 24 != 0x70 or self.strings is None:
            return None
        try:
            item = self.strings.get(token & 0xFFFFFF)
        except Exception:
            return None
        if item is None:
            return None
        return _text(item)

    def call(self, token: int) -> tuple[str, str] | None:
        table, index = token >> 24, token & 0xFFFFFF
        if index == 0:  # boş token (ECMA-335 II.22): `rows[-1]` son satırı verirdi
            return None
        try:
            if table == 0x2B:  # MethodSpec → genel yöntemin kendisi
                spec = self.tables.MethodSpec.rows[index - 1]
                return self._method(spec.Method.table.name, spec.Method.row, spec.Method.row_index)
            if table == 0x0A:
                return self._method("MemberRef", self.tables.MemberRef.rows[index - 1], index)
            if table == 0x06:
                return self._method("MethodDef", self.tables.MethodDef.rows[index - 1], index)
        except (AttributeError, IndexError, TypeError):
            return None
        return None

    def _method(self, table: str, row: Any, index: int) -> tuple[str, str] | None:
        name = _text(getattr(row, "Name", ""))
        if table == "MethodDef":
            return self.owner.get(int(index), ""), name
        parent = getattr(row, "Class", None)
        parent_row = getattr(parent, "row", None)
        if parent_row is None:
            return None
        if getattr(getattr(parent, "table", None), "name", "") == "TypeSpec":
            return self._generic_type(parent_row), name
        return _type_name(parent_row), name

    def _generic_type(self, spec_row: Any) -> str:
        """`List<string>` gibi TypeSpec: imza `GENERICINST (CLASS|VALUETYPE) TypeDefOrRef …` → genel türün
        adı (`System.Collections.Generic.List`1`); çözülemezse boş (eşleşmez)."""
        blob = bytes(getattr(getattr(spec_row, "Signature", None), "value", b"") or b"")
        if len(blob) < 3 or blob[0] != 0x15 or blob[1] not in (0x11, 0x12):
            return ""
        decoded = _compressed(blob, 2)
        if decoded is None:
            return ""
        tag, index = decoded[0] & 0x3, decoded[0] >> 2
        table = {0: "TypeDef", 1: "TypeRef"}.get(tag)
        rows = getattr(getattr(self.tables, table, None), "rows", None) if table else None
        if not rows or not 0 < index <= len(rows):
            return ""
        return _type_name(rows[index - 1])


def _compressed(blob: bytes, pos: int) -> tuple[int, int] | None:
    """ECMA-335 II.23.2 sıkıştırılmış tamsayı: (değer, sonraki konum)."""
    if pos >= len(blob):
        return None
    first = blob[pos]
    if first & 0x80 == 0:
        return first, pos + 1
    if first & 0xC0 == 0x80 and pos + 2 <= len(blob):
        return ((first & 0x3F) << 8) | blob[pos + 1], pos + 2
    if first & 0xE0 == 0xC0 and pos + 4 <= len(blob):
        return int.from_bytes(bytes([first & 0x1F]) + blob[pos + 1 : pos + 4], "big"), pos + 4
    return None


def extract(data: bytes, where: str, loaded: Loaded | None = None) -> list[InputConstant]:
    """Derlemedeki karşılaştırılan dizge sabitleri (tekrarsız, ilk görülen yer kalır).

    `loaded`: `dotnet.load` ile bir kez ayrıştırılmış derleme."""
    dn: Any = (load(data) if loaded is None else loaded)[0]
    found: dict[str, InputConstant] = {}
    try:
        if dn is None or getattr(dn, "net", None) is None or getattr(dn.net, "mdtables", None) is None:
            return []
        assembly = _Assembly(dn)
        methods = getattr(assembly.tables, "MethodDef", None)
        for index, method in enumerate((getattr(methods, "rows", None) or ())[:MAX_METHODS], 1):
            rva = int(getattr(method, "Rva", 0) or 0)
            if not rva:
                continue
            try:
                code = method_body(dn.get_data, rva)
                if code is None:
                    continue
                for value in compared_strings(code, assembly.string, assembly.call):
                    if usable(value) and value not in found:
                        owner = assembly.owner.get(index, "")
                        label = f"{owner}::{_text(method.Name)}" if owner else _text(method.Name)
                        found[value] = InputConstant(value=value, source="dotnet", where=f"{where} {label}")
            except Exception:  # bozuk gövde: yalnız bu yöntem atlanır
                continue
    except Exception:
        return list(found.values())
    return list(found.values())
