"""`events.jsonl` → `Report` — TDD-1 §16.2, ADR 0003.

Rapor YALNIZCA olay günlüğünden (ve duvar saati için run.json'dan) türetilir; böylece
`aegis report <run_dir>` aynı raporu her zaman yeniden üretebilir.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter
from pathlib import Path
from statistics import median
from typing import Any

from aegis.core.events import EventReader, RunEvent
from aegis.core.findings import Confidence, EvidenceRef, Finding, Severity
from aegis.core.maswe import maswe_for
from aegis.core.models import AppInfo, DeviceInfo, NetworkMode
from aegis.core.network import CaptureStatus, netloc
from aegis.core.report import Report, ReportRun, ReportSummary
from aegis.core.rundir import RunDir
from aegis.core.suppressions import SuppressionFile, load_suppressions, split

RUN_DIR_PLACEHOLDER = "<run_dir>"
SEVERITY_ORDER = (Severity.CRITICAL, Severity.HIGH, Severity.MEDIUM, Severity.LOW, Severity.INFO)
_CRASH_TYPES = {"crash_managed", "crash_native"}
NAMED_RATIO_NOTE = 0.5  # (W9) Windows'ta adı olan etkileşimli öğe oranı bunun altındaysa rapor not düşer

# budget_exhausted: `aegis run`; static_*: `aegis static` (eksiği kendi sınırlamasında yazar);
# duration_elapsed / stopped: `aegis net record`; authz_complete: `aegis authz`.
REPLAY_REASONS = {"replay_complete", "replay_reproduced"}  # planlandığı gibi biten yeniden oynatma
NORMAL_REASONS = {
    "budget_exhausted",
    "static_complete",
    "static_partial",
    "duration_elapsed",
    "stopped",
    "authz_complete",
}
HANG_WINDOW_S = 300.0  # cihazın kendi donması ile uygulamanınki arasında en çok bu kadar süre
# Android'in kendi süreci ya da arayüzü donmuş ("Process system isn't responding").
_DEVICE_HANG = re.compile(
    r"\b(process system|system ui)\b|\bsystem (işlemi|süreci)|sistem arayüzü", re.IGNORECASE
)
DEVICE_HANG_NOTE = (
    " Aynı sıralarda Android'in kendisi de yanıt vermiyordu; donma uygulamadan değil, yavaş ya da aşırı "
    "yüklü cihazdan gelmiş olabilir. Daha hızlı bir cihazda doğrulayın."
)
LOW_ACTIVITY_MIN_S = 120.0
LOW_ACTIVITY_PER_MIN = 10.0
SINGLE_SCREEN_ACTIONS = 100  # bu kadar eylemde tek ekran görüldüyse rapor not düşer
_MERGE_FIELDS = ("origins", "merged", "severity", "linked", "other_messages")
LIMITATION_FAKE = (
    "Sahte (fake) platform: bulgular modeldeki enjekte hatalardır, gerçek cihaz davranışı değildir."
)
LIMITATION_NO_NETWORK = "Ağ yakalama kapalıydı: ağ, gizlilik (3. taraf) ve yetkilendirme bulguları aranmadı."
LIMITATION_NETWORK_SCOPE = (
    "Ağ yakalama cihazın proxy ayarını kullanır: bu ayarı yok sayan kütüphanelerin (ör. Flutter) trafiği ve "
    "WebSocket iletilerinin içeriği görülmez. Google servislerinin trafiği uygulamanın sayılmaz."
)
LIMITATION_WIREGUARD_SCOPE = (
    "Ağ yakalama WireGuard tüneliyle yapıldı: cihazın kendisine (127.0.0.1) giden istekler, HTTP dışı "
    "protokoller ve WebSocket iletilerinin içeriği görülmez."
)
LIMITATION_NO_SCOPE = (
    "Kapsam dosyası (config/scope.yaml) yok: kullanıcı girdisinin üçüncü tarafa gitmesi (PRIV-3P-001) "
    "yalnızca bilinen analitik, reklam ve hata izleme adreslerinde arandı."
)
LIMITATION_NO_TRAFFIC = (
    "Uygulamadan hiç ağ akışı görülmedi: uygulama ağ kullanmıyor ya da cihazın proxy ayarını yok sayıyor. "
    "İkincisi için `network.mode: wireguard` deneyin (kurulum: `aegis net wireguard`)."
)
LIMITATION_NO_TRAFFIC_WIREGUARD = (
    "Uygulamadan hiç ağ akışı görülmedi: uygulama ağ kullanmıyor ya da yalnızca 127.0.0.1'e bağlanıyor "
    "(o istekler tünelden geçmez; emülatörde bilgisayara `10.0.2.2` ile ulaşılır)."
)
LIMITATION_NET_RECORD = (
    "Yalnızca ağ kaydı (`aegis net record`): uygulamayı araç kullanmadı; çökme, bellek ve "
    "gizlilik bulguları aranmadı."
)
LIMITATION_COMPOSE_COVERAGE = (
    "Uygulama tek pencereli görünüyor: pencere kapsama oranı anlamsız; ana kapsam ölçüsü "
    "ekran (hash) sayısıdır."
)
SELF_CLOSED_MIN = 10  # birkaç kapanış olağandır (geri tuşu, "Çıkış" düğmesi)
_DEATHS = frozenset({"crash_managed", "crash_native", "anr", "process_died", "oom_kill"})
LIMITATION_NOT_LAUNCHABLE = (
    "Uygulamanın başlatılabilir ekranı yok (başlatıcı etkinliği tanımlı değil; ör. yalnızca hızlı ayar "
    "kutucuğu, duvar kâğıdı ya da klavye): uygulama kuruldu ama keşfedilemedi. Yalnızca statik analiz "
    "bulguları var; çökme, bellek, gizlilik ve ağ bulguları aranmadı."
)
LIMITATION_STATIC_ONLY = (
    "Yalnızca statik analiz (`aegis static`): uygulama çalıştırılmadı; çökme, bellek, gizlilik ve ağ "
    "bulguları aranmadı."
)
LIMITATION_AUTHZ_ONLY = (
    "Yalnızca yetkilendirme testi (`aegis authz`): istekler önceki bir koşunun kaydından gönderildi; "
    "uygulama çalıştırılmadı, öteki bulgular aranmadı."
)
LIMITATION_NO_AUTHZ = (
    "Yetkilendirme (başka kullanıcının kaydına erişim, eksik kimlik doğrulama) denenmedi: `authz.enabled` "
    "kapalı. Yalnızca test yetkiniz olan sunucularda açın."
)
LIMITATION_AUTHZ_SCOPE = (
    "Yetkilendirme testi yalnızca uygulamanın bu koşuda gönderdiği istekleri dener; görülmeyen uç noktalar "
    "ve rol ayrımı (yönetici / kullanıcı) aranmadı."
)
LIMITATION_NO_COMPONENTS = (
    "Dışa açık bileşenler doğrudan başlatılıp denenmedi (bileşen fazı kapalı, statik analiz çalışmadı ya da "
    "denenecek bileşen yok)."
)
LIMITATION_COMPONENTS_SCOPE = (
    "Bileşen fazı yalnızca dışa açık ve izin korumasız bileşenleri dener. Servislere bağlanma (bind) ve "
    "Parcelable extra'lar denenmez; provider'larda ekleme, silme ve güncelleme yapılmaz."
)
LIMITATION_RAPID_FALLBACK = (
    "Sürücü hızlı dokunmayı desteklemediği için rapid tap ardışık tekil dokunuşlarla yapıldı; "
    "aralıklar garanti edilemedi (yarış hataları kaçmış olabilir)."
)
LIMITATION_NO_STORAGE = (
    "Uygulama depolaması okunamadı (derleme debuggable değil ya da tarama kapalı): "
    "parolanın/girdinin diske "
    "düz yazılması (PRIV-STORE) aranmadı."
)
LIMITATION_NO_PROCESS_DEATH = (
    "Süreç ölümü + geri yükleme senaryosu çalışmadı (sürücü desteklemiyor ya da kapalı); "
    "savedInstanceState hataları aranmadı."
)


def build_report(run_dir: RunDir) -> Report:
    events = list(EventReader(run_dir.events_path))
    manifest = _manifest(run_dir)
    started = _first(events, "run_started")
    finished = _first(events, "run_finished")
    app, device = _app_device(events)

    found = _doubt_anrs(_findings(events, run_dir), events)
    started_at = str(manifest.get("started_at", ""))
    findings, suppressed, expired = split(found, _suppressions(run_dir), _run_day(started_at))
    by_severity = Counter(f.severity for f in findings)
    device_events = [e.data.get("event", {}) for e in events if e.kind == "device_event"]
    crash_rule_findings = [f for f in found if f.rule_id.startswith("STAB-CRASH")]
    memory = [
        e.data["snapshot"]["memory_kb"]
        for e in events
        if e.kind == "telemetry" and e.data.get("snapshot", {}).get("memory_kb") is not None
    ]
    observed = [e for e in events if e.kind == "screen_observed" and e.data.get("is_target_app")]
    screens = {e.data["screen_hash"] for e in observed}
    windows = {str(e.data.get("window_name") or "") for e in observed}
    levels = Counter(
        int(e.data.get("abstraction_level", 1)) for e in {e.data["screen_hash"]: e for e in observed}.values()
    )
    declared = app.declared_screens if app else ()
    visited_declared = sorted(windows & set(declared))
    coverage = len(visited_declared) / len(declared) if declared else None
    graph = finished.data.get("graph", {}) if finished else {}
    stress: dict[str, Any] = (finished.data.get("stress") or {}) if finished else {}
    static = _static(events)
    ui_tree = _ui_tree(observed)
    network: dict[str, Any] = dict((finished.data.get("network") or {}) if finished else {})
    if network.get("authz"):
        network["authz"] = {**network["authz"], "checks": _authz_checks(events)}

    return Report(
        run=ReportRun(
            run_id=run_dir.run_id,
            app=app,
            device=device,
            started_at=started_at,
            duration_s=finished.ts if finished else (events[-1].ts if events else 0.0),
            mode=str(started.data.get("mode", "")) if started else "",
            master_seed=int(started.data.get("master_seed", 0)) if started else 0,
            tool_version=str(started.data.get("tool_version", "")) if started else "",
            config_sha256=started.data.get("config_sha256") if started else None,
            reason=str(finished.data.get("reason", "")) if finished else "",
        ),
        summary=ReportSummary(
            screens_discovered=len(screens),
            declared_screens=len(declared),
            screen_coverage=round(coverage, 4) if coverage is not None else None,
            actions=sum(1 for e in events if e.kind == "action_performed"),
            findings_by_severity={s: by_severity[s] for s in SEVERITY_ORDER if by_severity[s]},
            peak_memory_kb=max(memory) if memory else None,
            crashes=sum(1 for d in device_events if d.get("type") in _CRASH_TYPES),
            unique_crashes=len(crash_rule_findings),
            network_flows=sum(1 for e in events if e.kind == "network_flow"),
            endpoints=int(network.get("endpoints", 0)),
        ),
        findings=tuple(sorted(findings, key=_order)),
        suppressed=tuple(sorted(suppressed, key=lambda s: _order(s.finding))),
        coverage={
            "ui_tree": ui_tree,
            "visited_windows": sorted(w for w in windows if w),
            "declared_screens": list(declared),
            "visited_declared": visited_declared,
            "unvisited_declared": sorted(set(declared) - set(visited_declared)),
            "screens_by_abstraction_level": {str(k): v for k, v in sorted(levels.items())},
            "refined_screens": finished.data.get("refined_screens", 0) if finished else 0,
            "graph": graph,
        },
        static=static,
        network=network,
        stress=stress,
        components=dict((finished.data.get("components") or {}) if finished else {}),
        replay=dict((finished.data.get("replay") or {}) if finished else {}),
        limitations=tuple(
            _limitations(events, started, finished)
            + _stress_limitations(stress)
            + [
                f"Süresi dolan bastırma uygulanmadı: {s.label}, {s.expires:%Y-%m-%d} ({s.reason})."
                for s in expired
            ]
            + ([LIMITATION_COMPOSE_COVERAGE] if len(windows - {""}) == 1 and len(screens) >= 3 else [])
        ),
    )


def _device_hangs(events: list[RunEvent]) -> list[float]:
    """Cihazın kendisinin donduğu anlar: sistem diyaloğu ya da ortadan kaybolan sistem servisi."""
    times = []
    for event in events:
        if event.kind == "device_event":
            meta = (event.data.get("event") or {}).get("metadata") or {}
            other = meta.get("dialog") == "app_anr" and meta.get("other_app")
            if other and _DEVICE_HANG.search(str(meta.get("message") or "")):
                times.append(event.ts)
        elif event.kind == "recovery" and "Can't find service: " in str(event.data.get("error") or ""):
            times.append(event.ts)
    return times


def _doubt_anrs(findings: list[Finding], events: list[RunEvent]) -> list[Finding]:
    """Uygulamanın bütün donmaları cihazın donmasına yakınsa bulgu kalır, güveni `possible` olur (ADR 0063).
    Rapor kurulurken bakılır: cihazın donması çoğu kez uygulamanınkinden sonra görülür."""
    hangs = _device_hangs(events)
    anrs = [
        e.ts for e in events if e.kind == "device_event" and (e.data.get("event") or {}).get("type") == "anr"
    ]
    if not hangs or not anrs or any(min(abs(ts - h) for h in hangs) > HANG_WINDOW_S for ts in anrs):
        return findings
    return [
        f.model_copy(
            update={"confidence": Confidence.POSSIBLE, "description": f.description + DEVICE_HANG_NOTE}
        )
        if f.rule_id == "STAB-ANR-001"
        else f
        for f in findings
    ]


def _low_activity(events: list[RunEvent], finished: RunEvent | None) -> list[str]:
    if finished is None or finished.data.get("reason") != "budget_exhausted":
        return []
    actions = sum(1 for e in events if e.kind == "action_performed")
    if actions == 0 or finished.ts < LOW_ACTIVITY_MIN_S:
        return []
    if actions * 60 / finished.ts >= LOW_ACTIVITY_PER_MIN:
        return []
    return [
        f"Araç {finished.ts / 60:.0f} dakikada yalnızca {actions} eylem yapabildi (cihaz ya da uygulama "
        "yavaş): hata çıkmaması uygulamanın sağlam olduğunu göstermez. Daha hızlı bir cihazda ya da "
        "daha uzun koşun."
    ]


def _single_screen(events: list[RunEvent], finished: RunEvent | None) -> list[str]:
    """Ekranı hiç değişmeyen uygulamada bulgusuz rapor "sorun yok" gibi okunmasın."""
    if finished is None or finished.data.get("reason") != "budget_exhausted":
        return []
    actions = sum(1 for e in events if e.kind == "action_performed")
    screens = {
        e.data["screen_hash"] for e in events if e.kind == "screen_observed" and e.data.get("is_target_app")
    }
    if len(screens) != 1 or actions < SINGLE_SCREEN_ACTIONS:
        return []
    return [
        f"Koşu boyunca uygulamanın tek ekranı görüldü ({actions} eylem): gerisi denenmedi, bulgu çıkmaması "
        "uygulamanın sağlam olduğunu göstermez. Uygulama tek ekranlı değilse elle açıp dokunuşlara tepki "
        "verdiğine, giriş ya da izin beklemediğine bakın."
    ]


def _order(finding: Finding) -> tuple[int, str]:
    return SEVERITY_ORDER.index(finding.severity), finding.finding_id


def _suppressions(run_dir: RunDir) -> SuppressionFile:
    path = run_dir.suppressions_path
    return load_suppressions(path) if path.is_file() else SuppressionFile()


def _run_day(started_at: str) -> dt.date:
    """Bastırma süresi koşunun gününe göre değerlendirilir: rapor yeniden üretilince değişmez."""
    try:
        return dt.datetime.fromisoformat(started_at).date()
    except ValueError:
        return dt.datetime.now(dt.UTC).date()


def _shareable(path: Path) -> str:
    """Rapor başkasına verilir: mutlak yol (içinde kullanıcı adı geçer) yazılmaz.

    Çalışılan klasörün altındaki koşu göreli yolla, dışındaki yalnız klasör adıyla gösterilir.
    """
    if not path.is_absolute():
        return str(path)
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return path.name


def _findings(events: list[RunEvent], run_dir: RunDir) -> list[Finding]:
    found: dict[str, Finding] = {}
    occurrences: dict[str, int] = {}
    merged: dict[str, dict[str, Any]] = {}  # (A12) birleştirmeyle değişen alanlar: origins, merged, severity
    minimized: dict[str, tuple[str, ...]] = {}  # (A10) `aegis minimize` sonucu, koşu sonrası olay
    evidence: dict[str, list[EvidenceRef]] = {}
    platform: str | None = None
    consent = ""  # Windows replay'i açık onay ister; rapordaki komut kopyalanınca çalışmalı
    for event in events:
        if event.kind == "run_started":
            platform = event.data.get("platform")
            if platform == "windows":
                consent = " --allow-unisolated"
        if event.kind == "evidence":
            ref = EvidenceRef.model_validate(event.data["ref"])
            refs = evidence.setdefault(str(event.data["finding_id"]), [])
            if all(r.evidence_id != ref.evidence_id for r in refs):
                refs.append(ref)
            continue
        if event.kind == "finding_minimized":
            minimized[str(event.data["finding_id"])] = tuple(event.data["minimal_action_ids"])
            continue
        if event.kind != "finding":
            continue
        if event.data.get("new"):
            finding = Finding.model_validate(event.data["finding"])
            if finding.repro is not None:
                command = finding.repro.replay_command.replace(RUN_DIR_PLACEHOLDER, _shareable(run_dir.root))
                command += consent
                finding = finding.model_copy(
                    update={"repro": finding.repro.model_copy(update={"replay_command": command})}
                )
            found[finding.finding_id] = finding
        else:
            finding_id = str(event.data["finding_id"])
            occurrences[finding_id] = int(event.data["occurrences"])
            changed = merged.setdefault(finding_id, {})
            changed.update((k, event.data[k]) for k in _MERGE_FIELDS if k in event.data)
    for fid, changes in merged.items():
        if fid in found and changes:
            found[fid] = Finding.model_validate({**found[fid].model_dump(mode="json"), **changes})
    for fid, finding in list(found.items()):  # bağ iki yönlüdür; olayda yalnızca sonradan bulunanınki yazar
        for other in finding.linked:
            if other in found and fid not in found[other].linked:
                linked = (*found[other].linked, fid)
                found[other] = found[other].model_copy(update={"linked": linked})
    return [
        f.model_copy(
            update={
                "occurrences": occurrences.get(fid, f.occurrences),
                "maswe": maswe_for(f.rule_id, platform),
                "evidence": (*f.evidence, *evidence.get(fid, ())),
                "repro": (
                    f.repro.model_copy(update={"action_ids": minimized[fid], "minimized": True})
                    if f.repro is not None and fid in minimized
                    else f.repro
                ),
            }
        )
        for fid, f in found.items()
    ]


def _limitations(events: list[RunEvent], started: RunEvent | None, finished: RunEvent | None) -> list[str]:
    notes: list[str] = []
    if started and started.data.get("platform") == "fake":
        notes.append(LIMITATION_FAKE)
    if started and started.data.get("mode") == "static":
        notes.append(LIMITATION_STATIC_ONLY)
    elif started and started.data.get("mode") == "net_record":
        notes.append(LIMITATION_NET_RECORD)
    elif started and started.data.get("mode") == "authz":
        notes.append(LIMITATION_AUTHZ_ONLY)
        notes += _authz_limitations(finished)
    else:
        notes += _network_limitations(events, started, finished)
        notes += _component_limitations(started, finished)
    for event in events:
        if event.kind != "technical":
            continue
        name = event.data.get("name")
        if name == "not_launchable":
            notes.append(LIMITATION_NOT_LAUNCHABLE)
        elif name == "max_findings_reached":
            notes.append(
                f"Bulgu üst sınırına ulaşıldı ({event.data.get('limit')}); "
                "sonraki yeni bulgular kaydedilmedi."
            )
        elif name == "strategy_fallback":
            notes.append(
                f"İstenen strateji {event.data.get('requested')!r} henüz yok; "
                f"{event.data.get('used')!r} kullanıldı."
            )
        elif name == "oracles_disabled":
            notes.append(
                f"Sürücü yeteneği eksik olduğu için kapalı oracle'lar: {', '.join(event.data['oracles'])}."
            )
        elif name == "log_stream_restarted":
            notes.append(
                f"Cihaz log akışı ({event.data.get('stream')}) koptu ve yeniden başlatıldı; "
                "bu aralıktaki olaylar kaçırılmış olabilir (exit-info ile tamamlanmaya çalışıldı)."
            )
        elif name == "snapshot_unavailable":
            notes.append(
                "Emülatör snapshot'ı alınamadı; kurtarmada SNAPSHOT yerine yeniden kurulum kullanıldı."
            )
        elif name == "setup_flow_failed":
            notes.append(
                f"Setup flow {event.data.get('flow')!r} başarısız oldu ({event.data.get('error')}); "
                "keşif giriş gerektiren ekranlara ulaşamamış olabilir."
            )
        elif name == "static_summary":
            notes += [f"Statik analiz: {note}" for note in event.data.get("limitations") or []]
        elif name == "static_failed":
            notes.append(f"Statik analiz başarısız oldu ({event.data.get('error')}); statik bulgular eksik.")
        elif name == "translated_abi":
            notes.append(
                f"Uygulama {', '.join(event.data.get('built_for') or [])} için derlenmiş, cihaz "
                f"{event.data.get('device')}: kodu emülatör çevirerek çalıştırdı. Yavaşlık, ANR ve yerel "
                "çökmeler çeviriden gelebilir; bunları gerçek bir telefonda doğrulayın."
            )
        elif name == "missing_features":
            features = ", ".join(event.data.get("features") or [])
            notes.append(
                f"Uygulama bu cihazda olmayan donanımı şart koşuyor ({features}): mağaza onu böyle cihaza "
                "kurmaz. Açılış çökmeleri bundan olabilir; o donanımı olan bir telefonda doğrulayın."
            )
        elif name == "system_restarted":
            notes.append(
                "Android koşu sırasında kendini yeniden başlattı: o anda kapanan uygulama hata sayılmadı, "
                "ama yeniden başlamaya uygulamanın yol açıp açmadığı bilinmiyor."
            )
        elif name == "exit_info_unavailable":
            notes.append("Süreç çıkış sebepleri (exit-info) okunamadı; ölüm sebepleri eksik olabilir.")
        elif name == "proxy_died":
            notes.append(
                f"Ağ yakalama kesildi (t={event.ts:.1f} sn): proxy süreci öldü; sonraki trafik görülmedi."
            )
        elif name == "network_release_failed":
            notes.append(
                "Proxy öldükten sonra cihazın ağ ayarı geri alınamadı; uygulama bundan sonra ağsız kaldı."
            )
        elif name == "engine_error":
            notes.append(f"Koşu motor hatasıyla bitti: {event.data.get('error')}")
    capabilities = set(started.data.get("capabilities") or ()) if started else set()
    if started and started.data.get("platform") == "android" and "app_storage_read" not in capabilities:
        notes.append(LIMITATION_NO_STORAGE)
    notes += _low_activity(events, finished)
    notes += _single_screen(events, finished)
    if _device_hangs(events):
        notes.append(
            "Koşu sırasında Android'in kendisi yanıt vermedi (yavaş ya da aşırı yüklü cihaz): donma, "
            "yavaşlık ve boş ekran bulgularını başka bir cihazda doğrulayın."
        )
    closed = _self_closed(events)
    if closed >= SELF_CLOSED_MIN:
        notes.append(
            f"Uygulama {closed} kez çökme kaydı olmadan kapandı ve yeniden açıldı; keşif sığ kalmış "
            "olabilir. Açılışta çıkışa götüren bir uyarı (ör. desteklenmeyen cihaz) gösteriyor olabilir."
        )
    treeless = {
        e.data["screen_hash"]
        for e in events
        if e.kind == "screen_observed"
        and e.data.get("is_target_app")
        and not e.data.get("tree_available", True)
    }
    if treeless:
        notes.append(
            f"{len(treeless)} ekranda UI ağacı okunamadı; bu ekranlar görüntü hash'iyle ayırt edildi ve "
            "öğe düzeyinde keşfedilemedi; donuk ekran (UX-STUCK-001) bu ekranlarda aranmadı."
        )
    if started and started.data.get("platform") == "windows":
        notes += _windows_tree_notes(events, bool(treeless))
    counted = [
        (e.data.get("snapshot") or {}).get("metrics") or {}
        for e in events
        if e.kind == "telemetry" and ((e.data.get("snapshot") or {}).get("metrics") or {}).get("activities")
    ]
    if counted and not any(m.get("gc_forced") for m in counted):
        notes.append(
            "Ölçümden önce GC zorlanamadı (derleme debuggable değil, cihaz root'lu emülatör değil): "
            "kapatılan ekranların bellekte kalması (PERF-MEM-002) aranmadı."
        )
    evidence = (finished.data.get("evidence") or {}) if finished else {}
    if evidence.get("quota_exceeded"):
        notes.append(
            f"Kanıt kotası ({evidence.get('max_bytes', 0) // (1024 * 1024)} MB) aşıldı; bulguya bağlı "
            f"olmayan {evidence.get('removed', 0)} kanıt dosyası silindi (bulguların kanıtları korundu)."
        )
    if finished is None:
        notes.append("Koşu tamamlanmadı (run_finished olayı yok); rapor eksik olabilir.")
    elif finished.data.get("reason") == "driver_unresponsive":
        notes.append(
            f"Koşu yarıda kaldı: cihaz {finished.data.get('actions')} eylemden sonra yanıt vermedi ve "
            "geri getirilemedi. Bulgu çıkmaması uygulamanın sorunsuz olduğunu göstermez."
        )
    # not_launchable kendi notunu yazar
    elif finished.data.get("reason") not in NORMAL_REASONS | REPLAY_REASONS | {"not_launchable"}:
        notes.append(f"Koşu erken bitti: {finished.data.get('reason')}.")
    return list(dict.fromkeys(notes))  # aynı sınırlama (ör. tekrarlayan akış kopması) bir kez


def _self_closed(events: list[RunEvent]) -> int:
    """Çökme, donma ya da beklenmedik ölüm olayı olmadan kapanan uygulamanın yeniden açılma sayısı."""
    closed, explained = 0, False
    for event in events:
        if event.kind == "device_event":
            explained |= (event.data.get("event") or {}).get("type") in _DEATHS
        elif event.kind == "recovery":
            failed = event.data.get("step") == "failed"  # komut düştü: uygulamanın kapandığı görülmedi
            closed += event.data.get("reason") == "app_died" and not explained and not failed
            explained = False
    return closed


def _windows_tree_notes(events: list[RunEvent], blind: bool) -> list[str]:
    """(W9, ADR 0047 §4–5; W9b, ADR 0048 §8) Windows'ta ağaç kalitesi ve Swing sınırlaması."""
    notes: list[str] = []
    frameworks = set((_static(events).get("hints") or {}).get("ui_frameworks") or ())
    if blind and "swing" in frameworks:
        bridge = [
            e.data for e in events if e.kind == "technical" and e.data.get("name") == "java_access_bridge"
        ]
        # Köprü açıldıysa okunamayan tek tük ekranı genel "ağaç okunamadı" notu zaten anlatır.
        if not any(data.get("applied") for data in bridge):
            reason = str(bridge[-1].get("reason")) if bridge else "denenmedi"
            notes.append(
                "Java Swing arayüzü UI Automation'a boş görünür ve Java Access Bridge açılmadı "
                f"({reason}); ekranlar kör modda denendi."
            )
    ratio = _ui_tree([e for e in events if e.kind == "screen_observed" and e.data.get("is_target_app")])[
        "named_ratio"
    ]
    if ratio is not None and ratio < NAMED_RATIO_NOTE:
        notes.append(
            f"Ekrandaki etkileşimli öğelerin yalnız %{round(ratio * 100)}'inin adı var; bulgu konumları ve "
            "tekrar adımları koordinata ve yapısal yola dayanır."
        )
    return notes


def _network_limitations(
    events: list[RunEvent], started: RunEvent | None, finished: RunEvent | None
) -> list[str]:
    """Ağ yakalamanın neyi göremediği (TDD-2 §7.4)."""
    technical = {e.data.get("name"): e.data for e in events if e.kind == "technical"}
    if "proxy_start_failed" in technical:
        error = technical["proxy_start_failed"].get("error")
        return [f"Ağ yakalama başlatılamadı ({error}); ağ bulguları aranmadı."]
    if "proxy_started" not in technical:
        return [LIMITATION_NO_NETWORK]
    # Koşu yarıda kaldıysa özet yoktur; son ara denetim kullanılır.
    summary: dict[str, Any] = (finished.data.get("network") if finished else None) or technical.get(
        "capture_check", {}
    )
    wireguard = technical["proxy_started"].get("mode") == NetworkMode.WIREGUARD.value
    notes = [LIMITATION_WIREGUARD_SCOPE if wireguard else LIMITATION_NETWORK_SCOPE]
    if started and started.data.get("first_party_hosts") == []:
        notes.append(LIMITATION_NO_SCOPE)
    rejected = ", ".join(summary.get("rejected_hosts") or ())
    if rejected:
        notes.append(
            f"HTTPS içeriği görülemedi ({rejected}): uygulama proxy CA'sına güvenmiyor ya da sertifika "
            "sabitleme kullanıyor (NET-TLS-001). Çözüm: debug build + debug-overrides "
            "(`aegis cert export --format android-res`); release build debug-overrides'ı yok sayar. "
            "Root'lu emülatörde release build için: `network.ca_strategy: system_store_root`."
        )
    elif summary.get("status") == CaptureStatus.NO_TRAFFIC.value:
        notes.append(LIMITATION_NO_TRAFFIC_WIREGUARD if wireguard else LIMITATION_NO_TRAFFIC)
    blocked = {str(e.data.get("host")) for e in events if e.data.get("name") == "write_blocked"}
    if blocked:
        notes.append(
            f"`network.read_only` açık: yazma istekleri sunucuya ulaşmadı ({', '.join(sorted(blocked))}); "
            "uygulama 403 yanıtı gördü ya da yanıt alamadı. Gösterdiği hatalar bu yüzden olabilir."
        )
    if failed := technical.get("tunnel_failed"):
        notes.append(f"WireGuard tüneli yeniden açılamadı ({failed.get('error')}); sonraki trafik görülmedi.")
    if failed := technical.get("ca_injection_failed"):
        notes.append(
            f"Proxy CA'sı uygulamanın bazı süreçlerine eklenemedi ({failed.get('error')}); o süreçlerin "
            "HTTPS içeriği görülmemiş olabilir."
        )
    unknown = ", ".join(summary.get("unattributed_hosts") or ())
    if unknown:
        notes.append(
            f"Proxy CA'sını reddeden bazı bağlantıların sahibi belirlenemedi ({unknown}): cihazdaki "
            "başka bir uygulama ya da bu adreslerde sertifika sabitleme. Adresler uygulamanızınsa içerikleri "
            "görülmedi."
        )
    if mock := summary.get("offline_mock"):
        notes.append(
            f"Yanıtlar sunucudan değil önceki bir kayıttan verildi ({mock.get('recording', 0)} istek); "
            f"kayıtta olmayan {mock.get('missing', 0)} istek hata yanıtı aldı. Sunucu hataları aranmadı."
        )
    planned = {s["phase"] for s in (started.data.get("phase_plan") or ())} if started else set()
    if "net_chaos" in planned and not (summary.get("chaos") or {}).get("disrupted"):
        notes.append(
            "Ağ kaosu fazında hiçbir yanıt bozulamadı: uygulama bu sürede istek göndermedi ya da istekleri "
            "görülemedi. Daha uzun `--duration` deneyin."
        )
    if summary.get("authz"):
        notes += _authz_limitations(finished)
        if "authz_login_failed" in technical:
            notes.append(
                f"İkinci kullanıcının girişi yapılamadı ({technical['authz_login_failed'].get('error')})."
            )
    elif "authz_failed" in technical:
        notes.append(f"Yetkilendirme testi tamamlanamadı ({technical['authz_failed'].get('error')}).")
    elif finished is not None and not (started and started.data.get("replay_of")):
        notes.append(LIMITATION_NO_AUTHZ)
    servers = ", ".join(summary.get("server_tls_errors") or ())
    if servers:
        notes.append(
            f"Sunucu sertifikası doğrulanamadı ({servers}): uygulama gerçek yanıt yerine proxy hatası (502) "
            "aldı. Kendi imzalı geliştirme sunucusu için `network.upstream_insecure: true`."
        )
    return notes


def _authz_checks(events: list[RunEvent]) -> list[dict[str, Any]]:
    """Rapor tablosu: uç nokta, kim ne yanıt aldı, karar. Yanıt kesitleri bulguların kanıtındadır."""
    return [
        {
            "endpoint": f"{e.data['method']} {e.data['scheme']}://{netloc(e.data['host'], e.data['port'])}"
            f"{e.data['path_template']}",
            "statuses": {who: answer.get("status") for who, answer in e.data["answers"].items()},
            "verdict": e.data["verdict"],
            "reason": e.data["reason"],
        }
        for e in events
        if e.kind == "authz_check"
    ]


def _authz_limitations(finished: RunEvent | None) -> list[str]:
    summary: dict[str, Any] = ((finished.data.get("network") or {}) if finished else {}).get("authz") or {}
    if not summary:
        return []
    notes = [LIMITATION_AUTHZ_SCOPE]
    if not summary.get("user_b"):
        notes.append(
            "İkinci kullanıcının kimliği yoktu: başka kullanıcının kaydına erişim (AUTHZ-IDOR) denenmedi, "
            "yalnızca kimliksiz erişim denendi."
        )
    if not summary.get("planned"):
        notes.append(
            "Yetkilendirme testinde denenecek istek bulunamadı: kapsam dosyasındaki adreslere kimlik "
            "bilgisiyle giden başarılı istek görülmedi."
        )
    missing = int(summary.get("planned", 0)) - int(summary.get("tested", 0))
    if missing > 0:
        notes.append(
            f"Yetkilendirme testi erken durdu ({summary.get('stopped')}): {missing} uç nokta denenmedi."
        )
    if summary.get("inconclusive"):
        notes.append(
            f"Yetkilendirme testinde {summary['inconclusive']} uç nokta için karar verilemedi; nedenleri "
            "tabloda."
        )
    if scoped := (summary.get("skipped") or {}).get("out_of_scope"):
        notes.append(f"Kapsam dosyasında olmayan adreslerdeki {scoped} uç noktaya istek gönderilmedi.")
    return notes


def _component_limitations(started: RunEvent | None, finished: RunEvent | None) -> list[str]:
    if finished is None or (started and started.data.get("replay_of")):
        return []
    summary = finished.data.get("components") or {}
    if "elapsed_s" not in summary:
        return [LIMITATION_NO_COMPONENTS]
    if "denied_flags" in summary:
        notes = [
            "Windows saldırı yüzeyi: komut satırı argümanları, protokol adresleri ve dosya "
            "ilişkilendirmeleri uygulama yeniden başlatılarak denendi; sürükle-bırak ve paketli "
            "uygulamanın protokol etkinleştirmesi denenmedi."
        ]
        denied = summary.get("denied_flags") or []
        if denied:
            notes.append(
                f"Sistemi ya da kullanıcı verisini değiştirebileceği için {len(denied)} bayrak "
                f"denenmedi: {', '.join(denied[:5])}."
            )
        missing = int(summary["cases_planned"]) - int(summary["cases_run"]) - int(summary["skipped_repeat"])
        if missing > 0:
            notes.append(
                f"Bileşen fazı bütçesi ({summary['budget_s']} sn) doldu: planlanan "
                f"{summary['cases_planned']} vakadan {missing} tanesi denenmedi."
            )
        return notes
    notes = [LIMITATION_COMPONENTS_SCOPE]
    if summary.get("system_refusals"):
        notes.append(
            f"Bileşen fazında {summary['system_refusals']} çökme bulgu sayılmadı: uygulama arka plandayken "
            "servis başlatmaya çalıştı ve sistem reddetti (uygulamayı arka planda tutan araçtır)."
        )
    protected = (summary.get("skipped_components") or {}).get("permission_protected", 0)
    if protected:
        notes.append(f"İzinle korunan {protected} dışa açık bileşen denenmedi.")
    missing = int(summary["cases_planned"]) - int(summary["cases_run"]) - int(summary["skipped_repeat"])
    if missing > 0:
        notes.append(
            f"Bileşen fazı bütçesi ({summary['budget_s']} sn) doldu: planlanan {summary['cases_planned']} "
            f"vakadan {missing} tanesi denenmedi."
        )
    return notes


def _stress_limitations(stress: dict[str, Any]) -> list[str]:
    if not stress:
        return []
    notes: list[str] = []
    rapid = stress.get("rapid_tap") or {}
    if rapid.get("fallback_runs"):
        notes.append(LIMITATION_RAPID_FALLBACK)
    targets = rapid.get("target_interval_ms") or []
    mean = rapid.get("mean_interval_ms")
    if targets and mean is not None and mean > 2 * max(targets):
        notes.append(
            f"Rapid tap hedef aralığı tutturulamadı: gerçekleşen ortalama {mean} ms, hedef "
            f"{max(targets)} ms (sürücünün dokunma gecikmesi). Daha dar zamanlama gerektiren yarış "
            "hataları kaçmış olabilir."
        )
    if not (stress.get("weights") or {}).get("process_death"):
        notes.append(LIMITATION_NO_PROCESS_DEATH)
    return notes


def _first(events: list[RunEvent], kind: str) -> RunEvent | None:
    return next((e for e in events if e.kind == kind), None)


def _app_device(events: list[RunEvent]) -> tuple[AppInfo | None, DeviceInfo | None]:
    """Cihazlı ilk faz geçişi (LAUNCH) önceliklidir; yalnızca statik koşuda uygulama STATIC geçişindedir."""
    fallback: AppInfo | None = None
    for event in events:
        if event.kind == "phase_changed" and "app" in event.data:
            device = event.data.get("device")
            if device:
                return AppInfo.model_validate(event.data["app"]), DeviceInfo.model_validate(device)
            fallback = fallback or AppInfo.model_validate(event.data["app"])
    return fallback, None


def _ui_tree(observed: list[RunEvent]) -> dict[str, Any]:
    """(W9, ADR 0047 §4) Ağaç kalitesi: hedef ekranlar (her ekranın son gözlemi), kör ekranlar, ekran başına
    etkileşimli öğe medyanı ve adı olan etkileşimli öğelerin oranı."""
    last = {e.data["screen_hash"]: e.data for e in observed}
    counts = [int(d.get("actionable_count", 0)) for d in last.values()]
    actionable = sum(counts)
    named = sum(int(d.get("named_actionable_count", 0)) for d in last.values())
    return {
        "target_screens": len(last),
        "blind_screens": sum(1 for d in last.values() if not d.get("tree_available", True)),
        "median_actionable": median(counts) if counts else None,
        "named_ratio": round(named / actionable, 4) if actionable else None,
    }


def _static(events: list[RunEvent]) -> dict[str, Any]:
    """(A11) STATIC fazı özeti (`technical/static_summary`); yoksa boş."""
    for event in reversed(events):
        if event.kind == "technical" and event.data.get("name") == "static_summary":
            return {k: v for k, v in event.data.items() if k != "name"}
    return {}


def _manifest(run_dir: RunDir) -> dict[str, Any]:
    if not run_dir.manifest_path.is_file():
        return {}
    data = json.loads(run_dir.manifest_path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}
