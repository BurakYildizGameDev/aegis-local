"""Kanıt deposu — TDD-1 §16.1, ADR 0022.

- **İçerik adresli:** dosya adı içeriğin sha256'sından gelir; aynı içerik iki kez yazılmaz (aynı ekran 100
  kez görülse de tek PNG). Aynı içerik aynı `evidence_id`'yi alır.
- **Halka tampon:** kalıcı olmayan ekran görüntülerinden yalnızca son `ring_size` tanesi diskte kalır;
  bulgu oluşunca önceki birkaçı `pin` ile kalıcılaşır.
- **Kota:** toplam boyut `max_bytes`'ı aşarsa en eski kalıcı OLMAYAN dosyalar silinir; kalıcılar
  korunur (`quota_exceeded` rapora sınırlama olarak düşer).

Saat yok (K3): `captured_at` çağırandan gelir. Yollar koşu dizinine göreli ve `/` ayraçlıdır.
"""

from __future__ import annotations

import hashlib
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from aegis.core.findings import EvidenceKind, EvidenceRef

SUBDIRS: dict[EvidenceKind, str] = {
    EvidenceKind.SCREENSHOT: "screens",
    EvidenceKind.UI_TREE: "trees",
    EvidenceKind.LOG_EXCERPT: "logs",
    EvidenceKind.STACKTRACE: "stacks",
    EvidenceKind.NETWORK_FLOW: "network",
    EvidenceKind.FILE_EXCERPT: "files",
    EvidenceKind.TELEMETRY_SERIES: "telemetry",
    EvidenceKind.STATIC_LOCATION: "static",
}


@dataclass
class _Stored:
    ref: EvidenceRef
    size: int
    pinned: bool = False
    present: bool = True


class EvidenceStore:
    def __init__(self, run_root: Path, max_bytes: int, ring_size: int = 10) -> None:
        self.run_root = run_root
        self.max_bytes = max_bytes
        self.ring_size = ring_size
        self._by_sha: dict[str, _Stored] = {}
        self._by_id: dict[str, _Stored] = {}
        self._order: list[str] = []  # ekleme sırası (sha) — kotada en eski önce silinir
        self._ring: deque[str] = deque()  # kalıcı olmayan ekran görüntüleri (sha), en yeni sağda
        self.total_bytes = 0
        self.quota_exceeded = False
        self.removed = 0

    # ------------------------------------------------------------ yazma
    def put(
        self,
        data: bytes,
        kind: EvidenceKind,
        *,
        ext: str,
        captured_at: float,
        caption: str = "",
        pinned: bool = False,
    ) -> EvidenceRef:
        sha = hashlib.sha256(data).hexdigest()
        stored = self._by_sha.get(sha)
        if stored is not None and stored.present:
            if pinned:
                stored.pinned = True
            elif kind is EvidenceKind.SCREENSHOT:
                self._touch_ring(sha)
            return stored.ref
        rel = f"evidence/{SUBDIRS[kind]}/{sha[:16]}.{ext.lstrip('.')}"
        path = self.run_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if stored is None:
            ref = EvidenceRef(
                evidence_id=f"E{len(self._by_sha) + 1:06d}",
                kind=kind,
                path=rel,
                sha256=sha,
                captured_at=captured_at,
                caption=caption,
            )
            stored = _Stored(ref=ref, size=len(data), pinned=pinned)
            self._by_sha[sha] = stored
            self._by_id[ref.evidence_id] = stored
        else:  # daha önce silinmişti: aynı kimlikle geri yazıldı
            stored.present = True
            stored.pinned = stored.pinned or pinned  # _delete onu _order'dan zaten çıkardı
        self._order.append(sha)
        self.total_bytes += stored.size
        if kind is EvidenceKind.SCREENSHOT and not stored.pinned:
            self._touch_ring(sha)
        self._enforce_quota()
        return stored.ref

    def reuse_screen(self, evidence_id: str) -> bool:
        """Diskteki görüntüyü yeni çekilmiş gibi halka tamponun sonuna alır; silinmişse False."""
        stored = self._by_id.get(evidence_id)
        if stored is None or not stored.present:
            return False
        self._touch_ring(stored.ref.sha256)
        return True

    def pin(self, evidence_ids: list[str] | tuple[str, ...]) -> list[EvidenceRef]:
        """Kanıtları kalıcı yapar (halka tampondan ve kotadan korunur); diskteki ref'leri döndürür."""
        out: list[EvidenceRef] = []
        for evidence_id in evidence_ids:
            stored = self._by_id.get(evidence_id)
            if stored is None or not stored.present:
                continue
            stored.pinned = True
            if stored.ref.sha256 in self._ring:
                self._ring.remove(stored.ref.sha256)
            out.append(stored.ref)
        return out

    def recent_screens(self, count: int) -> list[EvidenceRef]:
        """Halka tampondaki en yeni `count` ekran görüntüsü (eskiden yeniye)."""
        if count <= 0:
            return []
        return [self._by_sha[sha].ref for sha in list(self._ring)[-count:]]

    def path_of(self, ref: EvidenceRef) -> Path:
        return self.run_root / ref.path

    @property
    def pinned_count(self) -> int:
        return sum(1 for s in self._by_sha.values() if s.pinned and s.present)

    # ------------------------------------------------------------ silme
    def _touch_ring(self, sha: str) -> None:
        if sha in self._ring:
            self._ring.remove(sha)
        self._ring.append(sha)
        while len(self._ring) > self.ring_size:
            self._delete(self._ring.popleft())

    def _enforce_quota(self) -> None:
        for sha in list(self._order):
            if self.total_bytes <= self.max_bytes:
                return
            stored = self._by_sha[sha]
            if not stored.pinned:
                self.quota_exceeded = True
                if sha in self._ring:
                    self._ring.remove(sha)
                self._delete(sha)
        if self.total_bytes > self.max_bytes:
            self.quota_exceeded = True  # yalnızca kalıcılar kaldı; onlar silinmez

    def _delete(self, sha: str) -> None:
        stored = self._by_sha[sha]
        if stored.pinned or not stored.present:
            return
        (self.run_root / stored.ref.path).unlink(missing_ok=True)
        stored.present = False
        self.total_bytes -= stored.size
        self._order.remove(sha)
        self.removed += 1
