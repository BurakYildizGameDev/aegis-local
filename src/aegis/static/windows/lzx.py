"""CAB içindeki LZX akışını açar ([MS-PATCH] biçimi, 32 KB – 2 MB pencere; W11, ADR 0045).

Saf Python. Bozuk girdi `LzxError` verir; çıktı `size` baytı aşamaz, geçersiz uzaklıkta okuma yapılmaz.
"""

from __future__ import annotations

import struct
import time

FRAME = 32768
_SLOTS = {15: 30, 16: 32, 17: 34, 18: 36, 19: 38, 20: 42, 21: 50}
_LENGTH_SYMBOLS = 249
_E8_MAX_FRAMES = 32768
_EXTRA = [0, 0, *(min((slot >> 1) - 1, 17) for slot in range(2, 50))]
_BASE = [sum((1 << bits) for bits in _EXTRA[:slot]) for slot in range(50)]

# Çözme tablosu: en uzun kod boyunca bit → (sembol << 5 | kod boyu); boş ağaçta boş liste
_Table = tuple[list[int], int]


class LzxError(ValueError):
    """LZX akışı bozuk ya da kesik."""


def _table(lengths: list[int]) -> _Table:
    longest = max(lengths)
    if longest == 0:
        return [], 0
    # Bellek ayrılmadan önce denetlenir: ağaç kod uzayını tam doldurmalı.
    if sum(1 << (longest - length) for length in lengths if length) != 1 << longest:
        raise LzxError("geçersiz Huffman ağacı")
    table: list[int] = []
    by_length: list[list[int]] = [[] for _ in range(longest + 1)]
    for symbol, length in enumerate(lengths):
        by_length[length].append(symbol)
    for length in range(1, longest + 1):
        repeat = 1 << (longest - length)
        for symbol in by_length[length]:
            table += [symbol << 5 | length] * repeat
    return table, longest


class _Bits:
    """16 bitlik küçük-uçlu sözcükler, en anlamlı bit önce. `pos` bit konumudur."""

    def __init__(self, data: bytes) -> None:
        self.raw = data + bytes(16 + len(data) % 2)
        swapped = bytearray(len(self.raw))
        swapped[0::2] = self.raw[1::2]
        swapped[1::2] = self.raw[0::2]
        self.data = bytes(swapped)
        self.pos = 0
        self.end = len(data) * 8

    def read(self, count: int) -> int:
        """En çok 32 bit."""
        start = self.pos >> 3
        value = int.from_bytes(self.data[start : start + 8], "big")
        shift = 64 - (self.pos & 7) - count
        self.pos += count
        self.check()
        return value >> shift & ((1 << count) - 1)

    def symbol(self, table: _Table) -> int:
        entries, longest = table
        if not entries:
            raise LzxError("boş Huffman ağacı kullanıldı")
        start = self.pos >> 3
        value = int.from_bytes(self.data[start : start + 8], "big")
        entry = entries[value >> (64 - (self.pos & 7) - longest) & ((1 << longest) - 1)]
        self.pos += entry & 31
        self.check()
        return entry >> 5

    def align(self) -> None:
        self.pos = (self.pos + 15) & ~15

    def check(self) -> None:
        if self.pos > self.end:
            raise LzxError("akış kesik")


def _read_lengths(bits: _Bits, lengths: list[int], first: int, last: int) -> None:
    """Kod boyları önceki bloktakilere göre fark olarak yazılır."""
    tree = _table([bits.read(4) for _ in range(20)])
    index = first
    while index < last:
        code = bits.symbol(tree)
        if code == 17:
            run, value = bits.read(4) + 4, 0
        elif code == 18:
            run, value = bits.read(5) + 20, 0
        elif code == 19:
            run = bits.read(1) + 4
            code = bits.symbol(tree)
            if code > 16:
                raise LzxError("geçersiz kod boyu")
            value = (lengths[index] - code) % 17
        else:
            run, value = 1, (lengths[index] - code) % 17
        if index + run > last:
            raise LzxError("kod boyları taşıyor")
        lengths[index : index + run] = [value] * run
        index += run


def decompress(data: bytes, size: int, window_bits: int, deadline: float = float("inf")) -> bytes:
    """CAB klasörünün birleştirilmiş bloklarını `size` bayta açar; `deadline` bir `time.monotonic` anıdır."""
    if window_bits not in _SLOTS:
        raise LzxError(f"geçersiz pencere ({window_bits})")
    bits = _Bits(data)
    out = bytearray()
    if size == 0:
        return b""
    window = 1 << window_bits
    main_lengths = [0] * (256 + 8 * _SLOTS[window_bits])
    length_lengths = [0] * _LENGTH_SYMBOLS
    main: _Table = ([], 0)
    lengths: _Table = ([], 0)
    aligned: _Table | None = None
    recent = (1, 1, 1)
    kind = block_end = 0
    e8_size = bits.read(32) if bits.read(1) else 0

    while len(out) < size:
        if time.monotonic() > deadline:
            raise LzxError("statik analizin zaman sınırı doldu")
        frame_end = min((len(out) // FRAME + 1) * FRAME, size)
        while len(out) < frame_end:
            if len(out) >= block_end:
                kind = bits.read(3)
                block_end = len(out) + bits.read(24)
                if kind not in (1, 2, 3):
                    raise LzxError(f"geçersiz blok türü ({kind})")
                if kind == 3:
                    bits.pos = (bits.pos // 16 + 1) * 16  # 1–16 bit dolgu
                    start = bits.pos >> 3
                    bits.pos += 96
                    bits.check()
                    recent = struct.unpack_from("<III", bits.raw, start)
                    continue
                aligned = _table([bits.read(3) for _ in range(8)]) if kind == 2 else None
                _read_lengths(bits, main_lengths, 0, 256)
                _read_lengths(bits, main_lengths, 256, len(main_lengths))
                main = _table(main_lengths)
                _read_lengths(bits, length_lengths, 0, _LENGTH_SYMBOLS)
                lengths = _table(length_lengths)
                if not main[0]:
                    raise LzxError("boş ana ağaç")
                continue
            stop = min(frame_end, block_end)
            if kind == 3:
                start = bits.pos >> 3
                count = stop - len(out)
                bits.pos += count * 8
                bits.check()
                out += bits.raw[start : start + count]
                if len(out) == block_end:
                    bits.align()  # tek uzunluklu blokta bir dolgu baytı
            else:
                recent = _tokens(bits, out, stop, window, main, lengths, aligned, recent)
                if len(out) > block_end or len(out) > size:
                    raise LzxError("eşleşme blok sınırını aşıyor")
        if kind != 3 or len(out) >= block_end:
            bits.align()
    if e8_size:
        _undo_e8(out, e8_size)
    return bytes(out)


def _tokens(
    bits: _Bits,
    out: bytearray,
    stop: int,
    window: int,
    main: _Table,
    lengths: _Table,
    aligned: _Table | None,
    recent: tuple[int, int, int],
) -> tuple[int, int, int]:
    """Sıcak döngü: bir sembol, uzunluğu ve uzaklığı en çok 53 bittir; 8 baytlık tek okuma yeter."""
    data, pos = bits.data, bits.pos
    main_table, main_bits = main
    main_mask = (1 << main_bits) - 1
    length_table, length_bits = lengths
    length_mask = (1 << length_bits) - 1
    aligned_table, aligned_bits = aligned or ([], 0)
    aligned_mask = (1 << aligned_bits) - 1
    r0, r1, r2 = recent
    extra_bits, bases = _EXTRA, _BASE
    from_bytes = int.from_bytes
    size = len(out)
    while size < stop:
        start = pos >> 3
        value = from_bytes(data[start : start + 8], "big")
        left = 64 - (pos & 7)
        entry = main_table[value >> (left - main_bits) & main_mask]
        left -= entry & 31
        symbol = entry >> 5
        if symbol < 256:
            out.append(symbol)
            size += 1
            pos = (start << 3) + 64 - left
            continue
        length = (symbol & 7) + 2
        slot = (symbol - 256) >> 3
        if length == 9:
            if not length_table:
                raise LzxError("boş uzunluk ağacı kullanıldı")
            entry = length_table[value >> (left - length_bits) & length_mask]
            left -= entry & 31
            length += entry >> 5
        if slot > 2:
            extra = extra_bits[slot]
            offset = bases[slot] - 2
            if aligned_table and extra >= 3:
                left -= extra - 3
                offset += (value >> left & ((1 << (extra - 3)) - 1)) << 3
                entry = aligned_table[value >> (left - aligned_bits) & aligned_mask]
                left -= entry & 31
                offset += entry >> 5
            elif extra:
                left -= extra
                offset += value >> left & ((1 << extra) - 1)
            r0, r1, r2 = offset, r0, r1
        elif slot == 1:
            r0, r1 = r1, r0
        elif slot == 2:
            r0, r2 = r2, r0
        pos = (start << 3) + 64 - left
        if not 0 < r0 <= size or r0 > window:
            raise LzxError("geçersiz geri uzaklık")
        begin = size - r0
        if r0 >= length:
            out += out[begin : begin + length]
        else:
            piece = out[begin:]
            out += (piece * (length // r0 + 1))[:length]
        size += length
    bits.pos = pos
    bits.check()
    return r0, r1, r2


def _undo_e8(out: bytearray, e8_size: int) -> None:
    """x86 `CALL` hedefleri sıkıştırmadan önce mutlak adrese çevrilmiştir; göreliye döndürülür."""
    if e8_size >= 1 << 31:
        e8_size -= 1 << 32
    for frame_start in range(0, min(len(out), _E8_MAX_FRAMES * FRAME), FRAME):
        frame_end = min(frame_start + FRAME, len(out))
        limit = frame_end - 10  # çerçevenin son 10 baytı çevrilmez
        at = out.find(b"\xe8", frame_start, max(limit, frame_start))
        while at >= 0:
            target = int.from_bytes(out[at + 1 : at + 5], "little", signed=True)
            if -at <= target < e8_size:
                target += e8_size if target < 0 else -at
                out[at + 1 : at + 5] = (target & 0xFFFFFFFF).to_bytes(4, "little")
            at = out.find(b"\xe8", at + 5, limit) if at + 5 < limit else -1
