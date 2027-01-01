"""Ekran grafiği — TDD-1 §7.2.

- Düğüm: `screen_hash` (ziyaret sayısı, pencere adı, hedef uygulama mı).
- Kenar: `(kaynak, aksiyon_imzası) → hedef`, gözlem sayısıyla. İmza `ActionType` + locator'ın kararlı
  kısmıdır (kimlik, yoksa sınıf+metin; sınırlar DEĞİL): aynı düğme farklı koşularda aynı imzayı verir.
- `path_to(hedef, başlangıç)`: en kısa aksiyon dizisi (BFS). Kurtarmadan sonra bir ekrana geri dönmek
  ve `unvisited_first`'ün az ziyaret edilmiş ekrana gitmesi için kullanılır.
- `to_json()`: `screen_graph.json` (raporda keşif haritası).

Kenar seçimi deterministiktir (eşit uzunluktaki yollarda en çok gözlenen kenar, sonra imza sırası):
aynı olay dizisi aynı yolu verir.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from aegis.core.models import Action, ActionType

# Yol planında bir kenar, aksiyon o hedefe en az bu oranda götürdüyse kullanılır (A6 cihaz ölçümü:
# yatay editörde aynı dokunuş 115 denemenin 113'ünde tam ekran klavyeye, 2'sinde listeye gitti; nadir
# sonucu "yol" saymak keşfi sonsuz döngüye soktu).
RELIABLE_EDGE = 0.5
# Ekran değiştirmesi beklenmeyen, yol planında kullanılmayan aksiyonlar.
_NON_NAVIGATING = frozenset(
    {
        ActionType.KEY,  # menüyü kapatabilir ama ancak seçili satır varken (ADR 0099)
        ActionType.WAIT,
        ActionType.ROTATE,
        ActionType.RESET,
        ActionType.LAUNCH,
    }
)
SIDEWAYS = frozenset({"left", "right"})


def action_signature(action: Action) -> str:
    """Aksiyonun ekran içinde kararlı kimliği (payload/sınır içermez)."""
    target = action.target
    if target is None:
        extra = action.params.get("direction") or action.params.get("key") or ""
        return f"{action.type.value}{':' + str(extra) if extra else ''}"
    if target.resource_id:
        ident = f"id={target.resource_id}"
    elif target.content_desc:
        ident = f"desc={target.content_desc}"
    elif target.text:
        ident = f"{target.class_name}|text={target.text[:60]}"
    else:
        ident = f"{target.class_name}|path={target.structural_path}"
    if action.type is ActionType.SCROLL and action.params.get("direction") in SIDEWAYS:
        ident += f"|{action.params['direction']}"  # aynı öğeyi aşağı kaydırmaktan ayrı aksiyon
    return f"{action.type.value}:{ident}"


@dataclass
class ScreenNode:
    screen_hash: str
    window_name: str = ""
    foreground_app: str = ""
    is_target_app: bool = True
    abstraction_level: int = 1
    visits: int = 0
    first_seq: int = 0


@dataclass
class ScreenGraph:
    nodes: dict[str, ScreenNode] = field(default_factory=dict)
    # (kaynak, imza) → {hedef: gözlem sayısı}
    edges: dict[tuple[str, str], dict[str, int]] = field(default_factory=dict)
    # (kaynak, imza) → yol planında tekrar oynatılacak örnek aksiyon (son gözlenen)
    templates: dict[tuple[str, str], Action] = field(default_factory=dict)
    tried: dict[tuple[str, str], int] = field(default_factory=dict)
    faulty: dict[tuple[str, str], int] = field(default_factory=dict)  # çökme/ANR ile ilişkilenen
    changed: dict[tuple[str, str], int] = field(default_factory=dict)  # ekranın içeriğini değiştirdi
    root: str | None = None

    # ------------------------------------------------------------ kayıt
    def observe(
        self,
        screen_hash: str,
        *,
        window_name: str = "",
        foreground_app: str = "",
        is_target_app: bool = True,
        abstraction_level: int = 1,
        seq: int = 0,
        new_visit: bool = True,
    ) -> ScreenNode:
        node = self.nodes.get(screen_hash)
        if node is None:
            node = ScreenNode(
                screen_hash, window_name, foreground_app, is_target_app, abstraction_level, first_seq=seq
            )
            self.nodes[screen_hash] = node
        if new_visit and is_target_app:
            node.visits += 1
            if self.root is None:
                self.root = screen_hash
        return node

    def record(self, source: str, action: Action, target: str) -> None:
        """`source` ekranında `action` yapıldı, `target` gözlendi (aynı ekran da olabilir)."""
        sig = action_signature(action)
        key = (source, sig)
        self.tried[key] = self.tried.get(key, 0) + 1
        bucket = self.edges.setdefault(key, {})
        bucket[target] = bucket.get(target, 0) + 1
        # Tehlikeli aksiyonlar (çıkış, hesabı sil) yol planında kullanılmaz: aksi halde giriş ekranına
        # "çıkış" üzerinden giden plan her setup flow'dan sonra yinelenir (A7'de fake'te 230 çıkış).
        if (
            action.origin != "recovery"
            and action.type not in _NON_NAVIGATING
            and not action.params.get("dangerous")
        ):
            self.templates[key] = action

    def mark_tried(self, source: str, action: Action) -> None:
        """Sonucu gözlenemeyen aksiyon (ör. uygulamayı öldürdü) yine de denenmiş sayılır."""
        key = (source, action_signature(action))
        self.tried[key] = self.tried.get(key, 0) + 1

    def mark_faulty(self, source: str, sig: str) -> None:
        key = (source, sig)
        self.faulty[key] = self.faulty.get(key, 0) + 1

    def mark_changed(self, source: str, action: Action) -> None:
        """Aksiyon ekranın içeriğini değiştirdi (ekran kimliği aynı kalmış olabilir)."""
        key = (source, action_signature(action))
        self.changed[key] = self.changed.get(key, 0) + 1

    # ------------------------------------------------------------ ScreenGraphView
    def visit_count(self, screen_hash: str) -> int:
        node = self.nodes.get(screen_hash)
        return node.visits if node else 0

    def tried_count(self, screen_hash: str, signature: str) -> int:
        return self.tried.get((screen_hash, signature), 0)

    def faulty_count(self, screen_hash: str, signature: str) -> int:
        return self.faulty.get((screen_hash, signature), 0)

    def changed_count(self, screen_hash: str, signature: str) -> int:
        return self.changed.get((screen_hash, signature), 0)

    def targets(self, screen_hash: str, signature: str) -> dict[str, int]:
        return dict(self.edges.get((screen_hash, signature), {}))

    def has_exit(self, screen_hash: str) -> bool:
        """Bu ekrandan başka bir ekrana (uygulama dışı dahil) geçildiği hiç görüldü mü?"""
        return any(
            target != screen_hash
            for (source, _), targets in self.edges.items()
            if source == screen_hash
            for target in targets
        )

    def is_target(self, screen_hash: str) -> bool:
        node = self.nodes.get(screen_hash)
        return node.is_target_app if node else True

    @property
    def target_screens(self) -> list[str]:
        return [h for h, n in self.nodes.items() if n.is_target_app and n.visits > 0]

    def path_to(self, target: str, start: str) -> list[Action] | None:
        """`start`'tan `target`'a en kısa aksiyon dizisi (BFS); yol yoksa None, aynıysa []."""
        if target == start:
            return []
        adjacency = self._adjacency()
        previous: dict[str, tuple[str, str]] = {}
        queue: deque[str] = deque([start])
        seen = {start}
        while queue:
            current = queue.popleft()
            for sig, nxt in adjacency.get(current, ()):
                if nxt in seen:
                    continue
                seen.add(nxt)
                previous[nxt] = (current, sig)
                if nxt == target:
                    return self._unwind(previous, start, target)
                queue.append(nxt)
        return None

    def siblings(self, screen_hash: str) -> list[str]:
        node = self.nodes.get(screen_hash)
        if node is None or not node.window_name:
            return []
        same = [
            n
            for n in self.nodes.values()
            if n is not node
            and n.is_target_app
            and (n.foreground_app, n.window_name) == (node.foreground_app, node.window_name)
        ]
        return [n.screen_hash for n in sorted(same, key=lambda n: (-n.visits, n.screen_hash))]

    def reachable(self, start: str) -> dict[str, int]:
        """`start`'tan ulaşılabilen hedef-uygulama ekranları → yol uzunluğu."""
        adjacency = self._adjacency()
        distance = {start: 0}
        queue: deque[str] = deque([start])
        while queue:
            current = queue.popleft()
            for _, nxt in adjacency.get(current, ()):
                if nxt not in distance:
                    distance[nxt] = distance[current] + 1
                    queue.append(nxt)
        return {h: d for h, d in distance.items() if self.is_target(h)}

    def leads_elsewhere(self, start: str) -> bool:
        """`start`'tan bir aksiyon (yol planına girmeyen döndürme dahil) başka hedef ekrana götürdü mü?"""
        return any(
            target != start and self.is_target(target)
            for (source, _), targets in self.edges.items()
            if source == start
            for target in targets
        )

    def _adjacency(self) -> dict[str, list[tuple[str, str]]]:
        """Yalnızca şablonu olan (tekrar oynatılabilir), hedef-uygulama içi ve güvenilir (`RELIABLE_EDGE`)
        kenarlar; her (kaynak, hedef) için en çok gözlenen imza; sıra deterministik."""
        best: dict[tuple[str, str], tuple[int, str]] = {}
        for (source, sig), targets in self.edges.items():
            if (source, sig) not in self.templates:
                continue
            total = sum(targets.values())
            for target, count in targets.items():
                if target == source or not self.is_target(target) or count / total < RELIABLE_EDGE:
                    continue
                key = (source, target)
                if key not in best or (-count, sig) < (-best[key][0], best[key][1]):
                    best[key] = (count, sig)
        adjacency: dict[str, list[tuple[str, str]]] = {}
        for (source, target), (_, sig) in sorted(best.items()):
            adjacency.setdefault(source, []).append((sig, target))
        return adjacency

    def _unwind(self, previous: dict[str, tuple[str, str]], start: str, target: str) -> list[Action]:
        steps: list[Action] = []
        node = target
        while node != start:
            source, sig = previous[node]
            steps.append(self.templates[(source, sig)])
            node = source
        steps.reverse()
        return steps

    # ------------------------------------------------------------ dışa aktarım
    def summary(self) -> dict[str, int]:
        return {
            "screens": len(self.target_screens),
            "nodes": len(self.nodes),
            "edges": sum(len(t) for t in self.edges.values()),
        }

    def to_json(self) -> dict[str, Any]:
        return {
            "version": 1,
            "root": self.root,
            "nodes": [
                {
                    "screen_hash": n.screen_hash,
                    "window_name": n.window_name,
                    "foreground_app": n.foreground_app,
                    "is_target_app": n.is_target_app,
                    "abstraction_level": n.abstraction_level,
                    "visits": n.visits,
                }
                for n in sorted(self.nodes.values(), key=lambda n: (n.first_seq, n.screen_hash))
            ],
            "edges": [
                {
                    "source": source,
                    "action": sig,
                    "target": target,
                    "count": count,
                    "faulty": self.faulty.get((source, sig), 0),
                }
                for (source, sig), targets in sorted(self.edges.items())
                for target, count in sorted(targets.items())
            ],
        }
