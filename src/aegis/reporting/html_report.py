"""`report.html` — TDD-1 §16.3, TDD-2 §13, ADR 0022.

Tek dosya: CSS/JS satır içi, dış kaynak YOK (CSP `default-src 'none'`; çevrimdışı açılır). Ekran
görüntüleri küçük önizleme olarak base64, tam boyut `evidence/` göreli bağlantısı. Jinja2 autoescape
açık: uygulama metinleri, log satırları ve fuzz payload'ları HTML olarak değil METİN olarak görünür.

Girdi yalnızca `Report` + koşu dizini (olaylar, ekran grafiği, kanıt dosyaları) — ADR 0003.
"""

from __future__ import annotations

import base64
import io
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from jinja2 import Environment, select_autoescape
from markupsafe import Markup, escape

from aegis.core.events import EventReader, RunEvent
from aegis.core.findings import EvidenceKind, Finding, Severity
from aegis.core.report import Report
from aegis.core.rundir import RunDir
from aegis.reporting.builder import SEVERITY_ORDER

THUMB_WIDTH = 270
INLINE_MAX_BYTES = 350_000  # Pillow yoksa bundan büyük görüntü gömülmez (yalnızca bağlantı)
TEXT_INLINE_MAX = 60_000  # stack trace / log önizlemesinin en fazla karakteri
MAP_MAX_NODES = 60
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
SEVERITY_LABELS = {
    Severity.CRITICAL: "kritik",
    Severity.HIGH: "yüksek",
    Severity.MEDIUM: "orta",
    Severity.LOW: "düşük",
    Severity.INFO: "bilgi",
}


@dataclass
class _Evidence:
    kind: str
    caption: str
    path: str
    thumb: str | None = None  # data: URI
    text: str | None = None
    missing: bool = False


@dataclass
class _Card:
    finding: Finding
    severity_label: str
    masvs_group: str
    evidence: list[_Evidence] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    minimal: list[str] = field(default_factory=list)  # (A10) `aegis minimize` sonrası adımlar


def render_html(report: Report, run_dir: RunDir) -> str:
    events = list(EventReader(run_dir.events_path)) if run_dir.events_path.is_file() else []
    actions = _action_texts(events)
    cards = [_card(f, run_dir, actions) for f in report.findings]
    env = Environment(autoescape=select_autoescape(default=True, default_for_string=True))
    env.filters["tojson_attr"] = lambda value: json.dumps(value, ensure_ascii=False)
    env.filters["code_spans"] = _code_spans
    template = env.from_string(
        resources.files("aegis.reporting").joinpath("templates/report.html.j2").read_text(encoding="utf-8")
    )
    started = next((e for e in events if e.kind == "run_started"), None)
    return template.render(
        report=report,
        cards=cards,
        severities=[
            (s.value, SEVERITY_LABELS[s], report.summary.findings_by_severity.get(s, 0))
            for s in SEVERITY_ORDER
        ],
        total=len(report.findings),
        map_svg=_map_svg(run_dir.screen_graph_path),
        timeline=_timeline(events),
        network_badge=_network_badge(report),
        capabilities=(started.data.get("capabilities") or []) if started else [],
        phase_plan=(started.data.get("phase_plan") or []) if started else [],
        strategy=(started.data.get("strategy") or "") if started else "",
        stress=report.stress,
        replay=report.replay,
        static=report.static,
    )


def _code_spans(text: str) -> Markup:
    """`Ters tırnak` içini <code> yapar. Metin önce kaçışlanır: uygulamadan gelen HTML yine metin kalır."""
    return Markup(_CODE_SPAN.sub(r"<code>\1</code>", str(escape(text))))


def write_html_report(report: Report, run_dir: RunDir) -> Path:
    path = run_dir.report_html_path
    tmp = path.with_suffix(".html.tmp")
    tmp.write_text(render_html(report, run_dir), encoding="utf-8", newline="\n")
    tmp.replace(path)
    return path


# ---------------------------------------------------------------- bulgu kartları
def _card(finding: Finding, run_dir: RunDir, actions: dict[str, str]) -> _Card:
    masvs = (
        finding.masvs.rsplit("-", 1)[0] if finding.masvs and finding.masvs.count("-") >= 2 else finding.masvs
    )
    card = _Card(finding, SEVERITY_LABELS[finding.severity], masvs or "MASVS dışı")
    for ref in finding.evidence:
        card.evidence.append(_evidence(ref.kind, ref.caption, ref.path, run_dir.root / ref.path))
    chain = finding.related_action_ids or (finding.repro.action_ids[-10:] if finding.repro else ())
    card.actions = [actions.get(a, a) for a in chain]
    if finding.repro is not None and finding.repro.minimized:
        card.minimal = [actions.get(a, a) for a in finding.repro.action_ids]
    return card


def _evidence(kind: EvidenceKind, caption: str, rel: str, path: Path) -> _Evidence:
    item = _Evidence(kind=kind.value, caption=caption, path=rel)
    if not path.is_file():
        item.missing = True
        return item
    if kind is EvidenceKind.SCREENSHOT:
        item.thumb = _thumbnail(path.read_bytes())
    elif kind in (
        EvidenceKind.STACKTRACE,
        EvidenceKind.LOG_EXCERPT,
        EvidenceKind.UI_TREE,
        EvidenceKind.FILE_EXCERPT,
        EvidenceKind.STATIC_LOCATION,
        EvidenceKind.NETWORK_FLOW,
    ):
        text = path.read_text(encoding="utf-8", errors="replace")
        item.text = text if len(text) <= TEXT_INLINE_MAX else text[:TEXT_INLINE_MAX] + "\n… (kısaltıldı)"
    return item


def _thumbnail(data: bytes) -> str | None:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as opened:
            image = opened.convert("RGB")
        if image.width > THUMB_WIDTH:
            image = image.resize((THUMB_WIDTH, max(1, round(image.height * THUMB_WIDTH / image.width))))
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=70)
        return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")
    except Exception:  # Pillow yok ya da görüntü çözülemedi: küçük PNG olduğu gibi gömülür
        pass
    if len(data) > INLINE_MAX_BYTES or not data.startswith(b"\x89PNG"):
        return None
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def _action_texts(events: list[RunEvent]) -> dict[str, str]:
    """Aksiyon kimliği → okunur özet ("A000012 tap com.x:id/save [stres]")."""
    out: dict[str, str] = {}
    for event in events:
        if event.kind != "action_planned":
            continue
        action = event.data.get("action") or {}
        target = action.get("target") or {}
        label = target.get("resource_id") or target.get("text") or target.get("content_desc") or ""
        parts = [str(action.get("action_id")), str(action.get("type"))]
        if label:
            parts.append(str(label))
        payload = action.get("payload")
        if payload:
            parts.append(repr(payload if len(payload) <= 60 else payload[:60] + "…"))
        origin = action.get("origin")
        if origin and origin != "explorer":
            parts.append(f"[{origin}]")
        out[str(action.get("action_id"))] = " ".join(parts)
    return out


# ---------------------------------------------------------------- keşif haritası
def _map_svg(path: Path) -> dict[str, Any] | None:
    """Ekran grafiği → katmanlı yerleşim (kökten BFS). Yalnızca hedef uygulama ekranları."""
    if not path.is_file():
        return None
    try:
        graph = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    nodes = {n["screen_hash"]: n for n in graph.get("nodes", []) if n.get("is_target_app")}
    if not nodes:
        return None
    edges: dict[str, set[str]] = defaultdict(set)
    faulty: set[tuple[str, str]] = set()
    for e in graph.get("edges", []):
        if e["source"] in nodes and e["target"] in nodes and e["source"] != e["target"]:
            edges[e["source"]].add(e["target"])
            if e.get("faulty"):
                faulty.add((e["source"], e["target"]))
    root = graph.get("root") if graph.get("root") in nodes else next(iter(nodes))
    layer = {root: 0}
    queue = [root]
    while queue:
        here = queue.pop(0)
        for nxt in sorted(edges[here]):
            if nxt not in layer:
                layer[nxt] = layer[here] + 1
                queue.append(nxt)
    deepest = max(layer.values(), default=0)
    for h in nodes:
        layer.setdefault(h, deepest + 1)  # kökten ulaşılamayanlar (ör. deep link) en sağda
    chosen = sorted(nodes, key=lambda h: (layer[h], -nodes[h].get("visits", 0), h))[:MAP_MAX_NODES]
    columns: dict[int, list[str]] = defaultdict(list)
    for h in chosen:
        columns[layer[h]].append(h)
    col_w, row_h, pad = 190, 64, 20
    pos: dict[str, tuple[int, int]] = {}
    for col_index, col in enumerate(sorted(columns)):
        for row, h in enumerate(columns[col]):
            pos[h] = (pad + col_index * col_w, pad + row * row_h)
    width = pad * 2 + max(1, len(columns)) * col_w
    height = pad * 2 + max(len(c) for c in columns.values()) * row_h
    lines = [
        {
            "x1": pos[s][0] + 150,
            "y1": pos[s][1] + 20,
            "x2": pos[t][0],
            "y2": pos[t][1] + 20,
            "faulty": (s, t) in faulty,
        }
        for s, targets in edges.items()
        for t in targets
        if s in pos and t in pos
    ]
    names: dict[str, int] = defaultdict(int)
    for h in pos:
        names[_short(nodes[h].get("window_name") or h)] += 1
    boxes = [
        {
            "x": x,
            "y": y,
            "label": _label(nodes[h].get("window_name") or h, h, names),
            "title": f"{nodes[h].get('window_name') or ''} · {h} · ziyaret {nodes[h].get('visits', 0)}",
            "root": h == root,
        }
        for h, (x, y) in pos.items()
    ]
    return {
        "width": width,
        "height": height,
        "boxes": boxes,
        "lines": lines,
        "hidden": max(0, len(nodes) - len(chosen)),
    }


def _label(window: str, screen_hash: str, names: dict[str, int]) -> str:
    """Aynı Activity'nin farklı ekranları (ör. tek Activity'li uygulama) kısa kimlikle ayrılır."""
    short = _short(window)
    if names[short] <= 1:
        return short
    return f"{short[:15]} #{screen_hash.rsplit(':', 1)[-1][:4]}"


def _short(text: str) -> str:
    text = text.rsplit(".", 1)[-1] if text.startswith(".") or "." in text else text
    return text if len(text) <= 22 else text[:21] + "…"


# ---------------------------------------------------------------- zaman çizelgesi
def _timeline(events: list[RunEvent]) -> dict[str, Any] | None:
    points: list[tuple[float, float | None, float | None]] = []
    for event in events:
        if event.kind != "telemetry":
            continue
        snap = event.data.get("snapshot") or {}
        mem = snap.get("memory_kb")
        cpu = snap.get("cpu_percent")
        if mem is None and cpu is None:
            continue
        points.append((event.ts, mem / 1024 if mem is not None else None, cpu))
    if len(points) < 2:
        return None
    width, height, pad = 760, 180, 34
    t0, t1 = points[0][0], points[-1][0]
    span = max(t1 - t0, 1e-6)
    mems = [p[1] for p in points if p[1] is not None]
    cpus = [p[2] for p in points if p[2] is not None]
    mem_hi = max(mems, default=0.0)
    mem_lo = min(mems, default=0.0)
    margin = max((mem_hi - mem_lo) * 0.1, 1.0)
    mem_base = max(0.0, mem_lo - margin)
    mem_max = mem_hi + margin
    cpu_max = max(100.0, max(cpus, default=0.0))

    def xy(t: float, v: float, top: float) -> str:
        x = pad + (t - t0) / span * (width - 2 * pad)
        y = height - pad - v / top * (height - 2 * pad)
        return f"{x:.1f},{y:.1f}"

    crashes = [
        pad + (e.ts - t0) / span * (width - 2 * pad)
        for e in events
        if e.kind == "device_event"
        and str((e.data.get("event") or {}).get("type", "")).startswith(("crash", "anr"))
        and t0 <= e.ts <= t1
    ]
    return {
        "width": width,
        "height": height,
        "pad": pad,
        "mem": " ".join(xy(t, m - mem_base, mem_max - mem_base) for t, m, _ in points if m is not None),
        "cpu": " ".join(xy(t, c, cpu_max) for t, _, c in points if c is not None),
        "mem_max": math.ceil(mem_max),
        "mem_min": math.floor(mem_base),
        "peak_mb": round(max(mems, default=0.0), 1),
        "duration": round(span),
        "crashes": [round(x, 1) for x in crashes],
    }


def _network_badge(report: Report) -> str:
    if not report.network:
        return "kapalı"
    return str(report.network.get("https_status") or "akış yok")
