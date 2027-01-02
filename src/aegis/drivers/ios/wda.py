"""WebDriverAgent istemcisi — ADR 0052 §3. Yalnız bu Mac'teki (127.0.0.1) simülatöre bağlanır."""

from __future__ import annotations

import http.client
import json
import socket
from typing import Any

from aegis.core.errors import DriverError, DriverTimeout
from aegis.core.models import Bounds

MAX_RESPONSE = 64 * 1024 * 1024
# Boşta bekleme kapalı: süregiden animasyon her dokunuşu saniyelerce geciktirir; motor kendisi bekler.
SETTINGS = {"waitForIdleTimeout": 0, "animationCoolOffTimeout": 0}


# WebDriverAgent istekleri sırayla işler ve arada bir takılır (ölçülen en uzun 58 sn): sınır bunun üstünde.
REQUEST_TIMEOUT_S = 90.0
SPRINGBOARD = "com.apple.springboard"  # ana ekran


class WdaError(DriverError):
    """WebDriverAgent isteği reddetti. `code`: WebDriver hata adı ("no such element" …)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}"[:500])
        self.code = code


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class WdaClient:
    def __init__(self, port: int, timeout_s: float = REQUEST_TIMEOUT_S) -> None:
        self.port = port
        self.timeout_s = timeout_s
        self.session = ""

    def request(
        self, method: str, path: str, body: dict[str, Any] | None = None, timeout_s: float | None = None
    ) -> Any:
        """Yanıtın `value` alanı."""
        limit = timeout_s or self.timeout_s
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=limit)
        try:
            conn.request(
                method,
                path,
                body=None if body is None else json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            raw = conn.getresponse().read(MAX_RESPONSE)
        except TimeoutError as exc:
            raise DriverTimeout(f"WebDriverAgent {limit:.0f} sn içinde yanıt vermedi: {path}") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise DriverError(f"WebDriverAgent'a ulaşılamadı: {type(exc).__name__}: {exc}") from exc
        finally:
            conn.close()
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise DriverError(f"WebDriverAgent yanıtı okunamadı: {path}") from exc
        envelope = as_dict(parsed)
        value = envelope.get("value")
        if isinstance(value, dict) and isinstance(value.get("error"), str):
            raise WdaError(value["error"], str(value.get("message") or ""))
        if method == "POST" and path == "/session":
            self.session = str(envelope.get("sessionId") or as_dict(value).get("sessionId") or "")
        return value

    def ready(self) -> bool:
        try:
            self.request("GET", "/status", timeout_s=5)
        except DriverError:
            return False
        return True

    def open_session(self) -> None:
        """Uygulamaya bağlı olmayan oturum: başlatma simctl ile yapılır."""
        self.request("POST", "/session", {"capabilities": {"alwaysMatch": {}}}, timeout_s=90)
        if not self.session:
            raise DriverError("WebDriverAgent oturumu açılamadı")
        self.post("/appium/settings", {"settings": SETTINGS})

    def post(self, path: str, body: dict[str, Any] | None = None, timeout_s: float | None = None) -> Any:
        return self.request("POST", f"/session/{self.session}{path}", body or {}, timeout_s)

    def get(self, path: str, timeout_s: float | None = None) -> Any:
        return self.request("GET", f"/session/{self.session}{path}", None, timeout_s)

    # ------------------------------------------------------------ gözlem
    def source(self, timeout_s: float | None = None) -> dict[str, Any]:
        value = self.request("GET", "/source?format=json", timeout_s=timeout_s)
        if not isinstance(value, dict):
            raise DriverError("ekran ağacı boş geldi")
        return value

    def active_app(self) -> tuple[str, int | None]:
        """Öndeki uygulamanın kimliği ve süreç numarası."""
        value = as_dict(self.request("GET", "/wda/activeAppInfo"))
        pid = value.get("pid")
        return str(value.get("bundleId") or ""), pid if isinstance(pid, int) and pid > 0 else None

    def screenshot(self) -> str:
        return str(self.request("GET", "/screenshot") or "")

    # ------------------------------------------------------------ parmak
    def tap(self, x: int, y: int) -> None:
        self.post("/wda/tap", {"x": x, "y": y})

    def gesture(self, steps: list[dict[str, Any]], timeout_s: float | None = None) -> None:
        """W3C dokunma dizisi: zamanlama WebDriverAgent'ta, HTTP gecikmesinden bağımsızdır."""
        self.post(
            "/actions",
            {
                "actions": [
                    {
                        "type": "pointer",
                        "id": "parmak",
                        "parameters": {"pointerType": "touch"},
                        "actions": steps,
                    }
                ]
            },
            timeout_s,
        )

    def focused(self) -> str | None:
        """Odaklı öğenin kimliği."""
        try:
            value = as_dict(self.get("/element/active"))
        except WdaError:
            return None
        return next((str(v) for v in value.values() if v), None)

    def element_bounds(self, element: str) -> Bounds | None:
        try:
            box = as_dict(self.get(f"/element/{element}/rect"))
            x, y = float(box["x"]), float(box["y"])
            right, bottom = x + float(box["width"]), y + float(box["height"])
            return Bounds(x1=round(x), y1=round(y), x2=round(right), y2=round(bottom))
        except (WdaError, KeyError, TypeError, ValueError, OverflowError):
            return None


def move(x: int, y: int, duration_ms: int = 0) -> dict[str, Any]:
    return {"type": "pointerMove", "duration": duration_ms, "x": x, "y": y}


def pause(duration_ms: int) -> dict[str, Any]:
    return {"type": "pause", "duration": duration_ms}


DOWN: dict[str, Any] = {"type": "pointerDown", "button": 0}
UP: dict[str, Any] = {"type": "pointerUp", "button": 0}


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}
