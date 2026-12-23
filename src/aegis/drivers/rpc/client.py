"""Sürücü RPC istemcisi (motor tarafı) — ADR 0040.

Motor için sıradan bir `BaseDriver`. Bağlantı koparsa bir sonraki çağrıda yeniden bağlanır. Yalnızca durum
değiştirmeyen çağrılar (`RETRY_SAFE`) aynı çağrı içinde yinelenir: dokunma, kurulum ya da olay boşaltmada
isteğin ajanda çalışıp çalışmadığı bilinemez; yinelemek aksiyonu iki kez yapabilir ya da olayları yutabilir.
Onlarda `DeviceUnavailable` döner ve motorun kurtarma yolu çalışır.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import re
import socket
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any, ClassVar, cast

from aegis import __version__
from aegis.core.canary import StorageScan
from aegis.core.clock import Clock
from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError, DeviceUnavailable
from aegis.core.models import (
    SCHEMA_VERSION,
    Action,
    Capability,
    EntryPoints,
    NetworkSpec,
    Platform,
    ResetLevel,
    TargetSpec,
)
from aegis.drivers.base import BaseDriver
from aegis.drivers.rpc.protocol import (
    CLIENT_MARGIN_S,
    DEFAULT_MAX_MESSAGE_BYTES,
    FILE_CHUNK_BYTES,
    PROTOCOL_VERSION,
    Configured,
    Hello,
    RpcError,
    Welcome,
    call_timeout_s,
    decode_body,
    encode_frame,
    exception_for,
    frame_length,
    load_result,
    request,
)

RETRY_SAFE = frozenset({"get_screen", "collect_telemetry", "device_info", "preflight"})


def _zip_folder(folder: Path) -> bytes:
    """(W11) Taşınabilir uygulama klasörü tek dosya olarak gönderilir. Bağlantılar izlenmez: klasörün
    dışındaki dosyalar ajana gitmemeli (yerel kopyalamadaki kuralın aynısı)."""
    with tempfile.TemporaryFile() as buffer:
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as bundle:
            for root, dirs, files in os.walk(folder, followlinks=False):
                for name in sorted((*dirs, *files)):
                    entry = Path(root) / name
                    if entry.is_symlink() or entry.is_junction():
                        raise ConfigError(f"Taşınabilir kaynak bağlantı içeremez: {name}")
                    bundle.write(entry, entry.relative_to(folder))
        buffer.seek(0)
        return buffer.read()


class RpcDriverClient(BaseDriver):
    """Uzak BaseDriver örneğini yerel sürücü gibi çağırır."""

    platform: ClassVar[Platform] = Platform.FAKE

    def __init__(
        self,
        host: str,
        port: int,
        token: str,
        timeout_s: float | None = None,
        connect_timeout_s: float = 5,
        share_dir: Path | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.host, self.port, self.token = host, port, token
        self.timeout_s, self.connect_timeout_s = timeout_s, connect_timeout_s
        self.share_dir = share_dir.resolve() if share_dir else None
        self.clock = clock  # motorun saati: ajan sürücüsünün saatini buna eşitler (ADR 0040, karar 8)
        self.capabilities_cache: frozenset[Capability] = frozenset()
        self.agent: Any = None
        self.shared_dir = False
        self._socket: socket.socket | None = None
        self._lock = threading.RLock()
        self._next_id = 1
        self._uploaded: dict[
            Path, str
        ] = {}  # yüklenmiş yapı dosyası → ajandaki file_id (iki kez gönderilmez)

    def connect(self) -> Welcome:
        self.close()
        try:
            self._socket = socket.create_connection((self.host, self.port), timeout=self.connect_timeout_s)
            result = self._request(
                "hello",
                Hello(
                    token=self.token,
                    protocol_version=PROTOCOL_VERSION,
                    schema_version=SCHEMA_VERSION,
                    tool_version=__version__,
                    clock=self.clock.now() if self.clock is not None else None,
                ).model_dump(mode="json"),
                retry=False,
            )
            welcome = Welcome.model_validate(result)
            # Platform sınıf düzeyinde bildirilir (ClassVar); uzak sürücünün platformu bu örneğe özgüdür.
            object.__setattr__(self, "platform", welcome.platform)
            self.capabilities_cache = welcome.capabilities
            self.agent = welcome.agent
            self.shared_dir = welcome.shared_dir
            return welcome
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        sock, self._socket = self._socket, None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            sock.close()

    def teardown(self) -> None:
        self._call("teardown")

    def configure(
        self, config: RunConfig, master_seed: int, run_id: str, artifact: Path | None = None
    ) -> None:
        """Ajandaki sürücüyü koşunun ayarlarıyla kurar. Yapı dosyası burada gider (setup yeniden
        yüklemez): sürücünün yetenekleri ona bağlı olabilir ve motor yetenekleri setup'tan önce okur."""
        result = Configured.model_validate(
            self._call(
                "configure",
                {
                    "config": config.model_dump(mode="json"),
                    "master_seed": master_seed,
                    "run_id": run_id,
                    "artifact": self._put_artifact(artifact) if artifact is not None else None,
                },
            )
        )
        object.__setattr__(self, "platform", result.platform)
        self.capabilities_cache = result.capabilities

    def capabilities(self) -> frozenset[Capability]:
        return self.capabilities_cache

    def supports(self, *caps: Capability) -> bool:
        return all(cap in self.capabilities_cache for cap in caps)

    def preflight(self) -> Any:
        return self._call("preflight")

    def device_info(self) -> Any:
        return self._call("device_info")

    def launch(self) -> None:
        self._call("launch")

    def reset_app_state(self, level: ResetLevel) -> None:
        self._call("reset_app_state", {"level": level.value})

    def get_screen(self) -> Any:
        return self._call("get_screen")

    def collect_telemetry(self) -> Any:
        return self._call("collect_telemetry")

    def drain_events(self) -> Any:
        return self._call("drain_events")

    def watch_strings(self, values: tuple[str, ...]) -> None:
        self._call("watch_strings", {"values": values})

    def drain_notices(self) -> Any:
        return self._call("drain_notices")

    def drain_log_lines(self) -> Any:
        return self._call("drain_log_lines")

    def scan_storage(self, values: tuple[str, ...]) -> StorageScan:
        return cast(StorageScan, self._call("scan_storage", {"values": values}))

    def entry_points(self) -> EntryPoints:
        return cast(EntryPoints, self._call("entry_points"))

    def reconnect(self) -> bool:
        """Kurtarmanın "bağlantıyı yenile" adımı. Uzak sürücüde ilk yenilenecek bağlantı RPC'nin kendisi:
        kopmuşsa yeniden kurulabildiyse True. Ardından ajandaki sürücü de kendi bağlantısını yeniler (Android:
        uiautomator2); onun False'u (yenilenecek bir şey yok) RPC'nin yenilenmesini geçersiz kılmaz."""
        renewed = False
        if self._socket is None:
            try:
                self.connect()
            except (OSError, RpcError):
                return False
            renewed = True
        try:
            remote = cast(bool, self._call("reconnect"))
        except DeviceUnavailable:
            return False
        return remote or renewed

    def release_network(self) -> None:
        self._call("release_network")

    def perform(self, action: Action) -> Any:
        return self._call("perform", {"action": action.model_dump(mode="json")})

    def setup(self, target: TargetSpec, network: NetworkSpec | None) -> Any:
        artifact = self._put_artifact(target.artifact_path)
        extras = tuple(self._put_artifact(path) for path in target.extra_artifacts)
        return self._call(
            "setup",
            {
                "artifact": artifact,
                "extra_artifacts": extras,
                "platform": target.platform.value,
                "app_id": target.app_id,
                "launch_args": target.launch_args,
                "network": network.model_dump(mode="json") if network else None,
            },
        )

    def capture_screenshot(self, dest: Path) -> Path:
        ref = self._call("capture_screenshot", {"name": dest.name})
        if ref.shared_path and self.share_dir:
            shared = (self.share_dir / ref.shared_path).resolve()
            if not shared.is_relative_to(self.share_dir):
                raise DeviceUnavailable("ajan paylaşım klasörü dışında bir yol bildirdi")
            data = shared.read_bytes()
        else:
            chunks = bytearray()
            offset = 0
            while offset < ref.size:
                chunk = self._call(
                    "file_read",
                    {
                        "file_id": ref.file_id,
                        "offset": offset,
                        "length": min(FILE_CHUNK_BYTES, ref.size - offset),
                    },
                )
                decoded = base64.b64decode(chunk.data_b64, validate=True)
                chunks.extend(decoded)
                offset += len(decoded)
                if not decoded:
                    raise DeviceUnavailable("ekran görüntüsü aktarımı yarıda kaldı")
            data = bytes(chunks)
            self._call("file_release", {"file_id": ref.file_id})
        if hashlib.sha256(data).hexdigest() != ref.sha256:
            raise DeviceUnavailable("ekran görüntüsü SHA-256 uyuşmuyor")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return dest

    def _put_artifact(self, path: Path) -> str:
        resolved = path.resolve()
        if self.share_dir:
            try:
                return resolved.relative_to(self.share_dir).as_posix()
            except ValueError:
                if not path.is_absolute() and not path.exists() and (self.share_dir / path).is_file():
                    return path.as_posix()
        if resolved in self._uploaded:
            return self._uploaded[resolved]
        folder = resolved.is_dir()
        data = _zip_folder(resolved) if folder else resolved.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        # Ajan addan yalnız uzantıyı kullanır; boşluk ve Türkçe harf protokolün ad kuralına uymaz.
        name = "klasor.zip" if folder else re.sub(r"[^A-Za-z0-9._-]", "_", resolved.name)[-128:]
        begin: dict[str, Any] = {"name": name, "size": len(data), "sha256": digest}
        if folder:  # yalnız gerektiğinde: eski ajan bilmediği alanı reddeder
            begin["folder"] = True
        ref = self._call("file_write_begin", begin)
        for offset in range(0, len(data), FILE_CHUNK_BYTES):
            encoded = base64.b64encode(data[offset : offset + FILE_CHUNK_BYTES]).decode("ascii")
            self._call("file_write_chunk", {"file_id": ref.file_id, "data_b64": encoded})
        file_id = cast(str, self._call("file_write_end", {"file_id": ref.file_id}).file_id)
        self._uploaded[resolved] = file_id
        return file_id

    def _call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        return self._request(method, params or {})

    def _reconnect(self, method: str) -> None:
        """Bağlantı yokken gelen çağrı: el sıkışmayı yineler. Ajanın reddi (meşgul, token, sürüm) motor için
        cihaz kaybıdır; kurtarma yolu bunu bekler."""
        try:
            self.connect()
        except RpcError as exc:
            raise DeviceUnavailable(f"RPC ajanına yeniden bağlanılamadı ({method}): {exc}") from exc

    def _timeout(self, method: str) -> float:
        if self.timeout_s is not None:
            return self.timeout_s
        return call_timeout_s(method) + CLIENT_MARGIN_S

    def _request(self, method: str, params: dict[str, Any], retry: bool = True) -> Any:
        retry = retry and method in RETRY_SAFE
        with self._lock:
            for attempt in range(2 if retry else 1):
                try:
                    if self._socket is None:
                        self._reconnect(method)
                    assert self._socket is not None
                    self._socket.settimeout(self._timeout(method))
                    msg_id = self._next_id
                    self._next_id += 1
                    self._socket.sendall(encode_frame(request(msg_id, method, params)))
                    header = self._recv_exact(self._socket, 4)
                    length = frame_length(header, DEFAULT_MAX_MESSAGE_BYTES)
                    msg = decode_body(self._recv_exact(self._socket, length))
                    if "error" in msg:
                        error = msg["error"]
                        raise exception_for(int(error["code"]), str(error["message"]), error.get("data"))
                    return load_result(method, msg.get("result"))
                except OSError as exc:  # TimeoutError da OSError
                    self.close()
                    if attempt == 0 and retry:
                        continue
                    raise DeviceUnavailable(f"RPC ajanıyla bağlantı koptu ({method})") from exc
                except RpcError:
                    raise
            raise DeviceUnavailable("RPC çağrısı başarısız oldu")

    @staticmethod
    def _recv_exact(sock: socket.socket, length: int) -> bytes:
        data = bytearray()
        while len(data) < length:
            chunk = sock.recv(length - len(data))
            if not chunk:
                raise OSError("bağlantı kapandı")
            data.extend(chunk)
        return bytes(data)
