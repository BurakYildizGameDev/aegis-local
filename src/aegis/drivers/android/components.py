"""Dışa açık bileşenleri ve deep link'leri `am` ile doğrudan açma — TDD-2 §9, ADR 0026, ADR 0027.

- Extra'lar tiplidir (`core.intents.IntentExtra` → `--es/--ei/--el/--ef/--ez/--eu/--esa/--esn`). Bütün
  argümanlar `AdbClient.shell` içinde `shlex.quote`'lanır (K7): payload cihaz kabuğunda çalışmaz.
- Activity'ler `NEW_TASK | MULTIPLE_TASK` ile başlatılır. Aksi halde bileşen zaten en üstteyse Android
  yeni örnek açmaz, intent'i çalışan örneğe iletir ("delivered to currently running top-most instance")
  ve deneme `onCreate` yolunu hiç sınamaz (API 34'te ölçüldü).
- `-W` kullanılmaz: art arda çökmelerden sonra 10 sn bekleyebiliyor (ölçüldü) ve faz bütçesini yiyor.
  Bekleme süresini motor belirler (`settle_ms`).
- `am` başarısızlıkta da 0 dönebilir ("Error type 3"); sonuç çıktıdan okunur.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from aegis.core.errors import DriverError
from aegis.core.intents import IntentExtra
from aegis.drivers.android.adb import AdbClient, CompletedCommand, classify_error, quote_shell

COMPONENT_DENIED = "COMPONENT_DENIED"  # exported değil ya da izin istiyor
COMPONENT_NOT_FOUND = "COMPONENT_NOT_FOUND"
DEEP_LINK_UNRESOLVED = "DEEP_LINK_UNRESOLVED"  # adres uygulamanın hiçbir filtresine uymuyor
COMPONENT_BAD_INTENT = "COMPONENT_BAD_INTENT"  # `am` intent'i kuramadı: uygulamaya ulaşmadı
FLAG_NEW_INSTANCE = "0x18000000"  # FLAG_ACTIVITY_NEW_TASK | FLAG_ACTIVITY_MULTIPLE_TASK
ACTION_VIEW = "android.intent.action.VIEW"
START_TIMEOUT_S = 15.0
MAX_COMMAND_LOG = 500

_FLAGS: dict[str, str] = {
    "string": "--es",
    "int": "--ei",
    "long": "--el",
    "float": "--ef",
    "bool": "--ez",
    "uri": "--eu",
    "string_array": "--esa",
    "null": "--esn",
}
_DENIED = re.compile(r"SecurityException|Permission Denial")
_NOT_FOUND = re.compile(
    r"Error type 3|does not exist|unable to resolve Intent|Error: Not found", re.IGNORECASE
)
_BAD_INTENT = re.compile(r"Exception occurred while executing|NumberFormatException|IllegalArgumentException")
_DELIVERED = "delivered to currently running top-most instance"


class ComponentError(DriverError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def extra_args(extras: Sequence[IntentExtra]) -> list[str]:
    """Tipli extra'lar → `am` bayrakları. Tırnaklama burada YAPILMAZ (tek yer: `quote_shell`)."""
    args: list[str] = []
    for extra in extras:
        args += [_FLAGS[extra.type], extra.key]
        match extra.type:
            case "null":
                continue
            case "string" | "uri":
                args.append(extra.text)
            case "bool":
                args.append("true" if extra.value else "false")
            case "string_array":
                assert isinstance(extra.value, tuple)
                args.append(",".join(item.replace(",", "\\,") for item in extra.value))
            case _:
                args.append(str(extra.value))
    return args


class ComponentLauncher:
    def __init__(self, adb: AdbClient, package: str) -> None:
        self.adb = adb
        self.package = package

    def start_activity(
        self,
        name: str,
        action: str | None = None,
        categories: Sequence[str] = (),
        data: str | None = None,
        mime_type: str | None = None,
        extras: Sequence[IntentExtra] = (),
    ) -> dict[str, Any]:
        head = ["am", "start", "-f", FLAG_NEW_INSTANCE]
        return self._run(head, name, action, categories, data, mime_type, extras)

    def open_uri(
        self, uri: str, categories: Sequence[str] = (), mime_type: str | None = None
    ) -> dict[str, Any]:
        """Adresi paketle sınırlı örtük intent ile açar: hedefi, gerçek bir bağlantıda olduğu gibi,
        uygulamanın intent-filter'ları belirler."""
        head = ["am", "start", "-f", FLAG_NEW_INSTANCE]
        try:
            return self._run(head, None, ACTION_VIEW, categories, uri, mime_type, ())
        except ComponentError as exc:
            if exc.code == COMPONENT_NOT_FOUND:
                raise ComponentError(DEEP_LINK_UNRESOLVED, exc.detail) from exc
            raise

    def start_service(
        self, name: str, action: str | None = None, extras: Sequence[IntentExtra] = ()
    ) -> dict[str, Any]:
        return self._run(["am", "startservice"], name, action, (), None, None, extras)

    def send_broadcast(
        self, name: str, action: str | None = None, extras: Sequence[IntentExtra] = ()
    ) -> dict[str, Any]:
        return self._run(["am", "broadcast"], name, action, (), None, None, extras)

    def _run(
        self,
        head: list[str],
        name: str | None,
        action: str | None,
        categories: Sequence[str],
        data: str | None,
        mime_type: str | None,
        extras: Sequence[IntentExtra],
    ) -> dict[str, Any]:
        argv = list(head)
        if name is not None:
            argv += ["-n", name if "/" in name else f"{self.package}/{name}"]
        if action:
            argv += ["-a", action]
        for category in categories:
            argv += ["-c", category]
        if data is not None:
            argv += ["-d", data]
        if mime_type:
            argv += ["-t", mime_type]
        argv += extra_args(extras)
        if name is None:
            argv.append(self.package)
        out = self.adb.shell(*argv, check=False, timeout_s=START_TIMEOUT_S)
        raise_for_output(out)
        line = quote_shell(argv)
        achieved: dict[str, Any] = {
            "rc": out.rc,
            "command": line if len(line) <= MAX_COMMAND_LOG else f"{line[:MAX_COMMAND_LOG]}…",
        }
        if _DELIVERED in out.output:
            achieved["delivered_to_existing"] = True  # singleTop/singleTask: yalnızca onNewIntent sınandı
        return achieved


def raise_for_output(out: CompletedCommand) -> None:
    """`am` çıktısını sınıflandırır; bileşen başlatılamadıysa `ComponentError`."""
    # `am` intent'i geri yazar ("Starting: Intent { dat=… }"): payload sınıflandırmayı yanıltmasın.
    text = "\n".join(line for line in out.output.splitlines() if not line.startswith("Starting: "))
    if _DENIED.search(text):
        raise ComponentError(COMPONENT_DENIED, _reason(text, _DENIED))
    if _NOT_FOUND.search(text):
        raise ComponentError(COMPONENT_NOT_FOUND, _reason(text, _NOT_FOUND))
    if _BAD_INTENT.search(text):
        raise ComponentError(COMPONENT_BAD_INTENT, text[-300:] if out.rc == 0 else text[:300])
    if out.rc != 0:
        raise classify_error(out)


def _reason(text: str, pattern: re.Pattern[str]) -> str:
    return next((line.strip() for line in text.splitlines() if pattern.search(line)), text)[:300]
