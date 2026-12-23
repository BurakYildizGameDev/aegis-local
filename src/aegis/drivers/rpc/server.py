"""Sürücü RPC sunucusu (ajan tarafı) — ADR 0040.

Tek bağlantıya hizmet eder; sürücü çağrıları tek bir işçi thread'inde, `call_timeout_s` üst süresiyle çalışır.
İstemcinin verdiği yol açılmaz: yüklenen dosyalar `work_dir` altında sunucunun ürettiği adla tutulur,
yapı dosyası yolu yalnızca paylaşılan klasörün içinde çözülür.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import platform as host_platform
import secrets
import shutil
import socket
import threading
import time
import zipfile
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, cast

from aegis import __version__
from aegis.core.config import RunConfig
from aegis.core.errors import DriverTimeout
from aegis.core.models import Platform, TargetSpec
from aegis.drivers.base import BaseDriver
from aegis.drivers.rpc.protocol import (
    DEFAULT_CALL_TIMEOUT_S,
    DEFAULT_MAX_MESSAGE_BYTES,
    HANDSHAKE_TIMEOUT_S,
    IDLE_TIMEOUT_S,
    METHODS,
    TOKEN_MIN_LENGTH,
    AgentInfo,
    Configured,
    ConfigureParams,
    ErrorCode,
    FileChunk,
    FileIdParams,
    FileReadParams,
    FileRef,
    FileWriteBeginParams,
    FileWriteChunkParams,
    Hello,
    RpcError,
    ScreenshotParams,
    SetupParams,
    Welcome,
    call_timeout_s,
    check_versions,
    decode_body,
    dump_result,
    encode_frame,
    error_for,
    error_response,
    frame_length,
    parse_params,
    response,
)

MAX_PENDING_UPLOADS = 8
MAX_FOLDER_BYTES = 2 * 1024**3  # açılmış klasör; yerel taşınabilir kopyanın sınırıyla aynı
# Yeni bağlantı geldiğinde önceki hâlâ açıksa bu kadar beklenir: az önce kapanan istemcinin yeri boşalsın.
TAKEOVER_WAIT_S = 2.0


class AgentClock:
    """Ajandaki sürücünün saati: istemcinin zaman tabanında (ADR 0040, karar 8).

    `SystemClock` `time.monotonic()` kullanır; başlangıcı makinenin açılışıdır, iki makinede ortak değildir.
    El sıkışmada istemcinin saati gelir ve fark burada tutulur. Hata, iletinin tek yönlü gecikmesi kadardır
    (yerel ağda milisaniyeler); iki makinenin monotonik saatlerinin kayması bir saatlik koşuda da milisaniye
    düzeyindedir. Yeniden bağlanmada fark yeniden ölçülür.
    """

    def __init__(self) -> None:
        self.offset = 0.0

    def now(self) -> float:
        return time.monotonic() + self.offset

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)

    def sync(self, client_now: float) -> None:
        self.offset = client_now - time.monotonic()


class RpcDriverServer:
    """Tek istemciye hizmet veren uzunluk önekli RPC sunucusu."""

    def __init__(
        self,
        driver: BaseDriver | None,
        token: str,
        host: str = "127.0.0.1",
        port: int = 0,
        share_dir: Path | None = None,
        work_dir: Path = Path("."),
        max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES,
        call_timeout_s: float = DEFAULT_CALL_TIMEOUT_S,
        idle_timeout_s: float = IDLE_TIMEOUT_S,
        takeover_wait_s: float = TAKEOVER_WAIT_S,
        clock: AgentClock | None = None,
        driver_factory: Callable[[RunConfig, int, str, Path | None], BaseDriver] | None = None,
        platform: Platform | None = None,
    ) -> None:
        if len(token) < TOKEN_MIN_LENGTH:
            raise ValueError("token en az 32 karakter olmalı")
        if driver is None:
            if driver_factory is None or platform is None:
                raise ValueError("driver=None için driver_factory ve platform gereklidir")
            self.platform = platform
        else:
            self.platform = platform or driver.platform
        self.driver = driver
        self.driver_factory = driver_factory
        self.token = token
        self.host = host
        self.port = port
        self.share_dir = share_dir.resolve() if share_dir else None
        self.work_dir = work_dir.resolve()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.max_message_bytes = max_message_bytes
        self.call_timeout_s = call_timeout_s
        self.idle_timeout_s = idle_timeout_s
        self.takeover_wait_s = takeover_wait_s
        self.clock = clock  # sürücünün saati; None: sürücü kendi saatini kullanır (aynı süreçteki testler)
        self._listener: socket.socket | None = None
        self._stop = threading.Event()
        self._active = threading.Lock()
        self._client: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._uploads: dict[str, _Upload] = {}
        self._files: dict[str, Path] = {}
        self._driver_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aegis-rpc-driver")
        self._driver_future: Future[Any] | None = None
        self._driver_lock = threading.Lock()

    def start(self) -> int:
        if self._listener is not None:
            return int(self._listener.getsockname()[1])
        listener = socket.socket(socket.AF_INET6 if ":" in self.host else socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.settimeout(0.2)
        listener.bind((self.host, self.port))
        listener.listen(5)
        self._listener = listener
        self.port = int(listener.getsockname()[1])
        return self.port

    def serve_forever(self) -> None:
        self.start()
        assert self._listener is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                raise
            if self._stop.is_set():  # kapanırken gelen bağlantıya hizmet verilmez
                with contextlib.suppress(OSError):
                    conn.close()
                break
            if not self._active.acquire(timeout=self.takeover_wait_s):
                with contextlib.suppress(OSError):
                    conn.settimeout(1)
                    self._send(conn, error_response(None, ErrorCode.BUSY, "ajan meşgul", {}))
                conn.close()
                continue
            self._client = conn
            threading.Thread(target=self._serve_client, args=(conn,), daemon=True).start()

    def serve_in_thread(self) -> threading.Thread:
        self.start()
        self._thread = threading.Thread(target=self.serve_forever, name="aegis-rpc-server", daemon=True)
        self._thread.start()
        return self._thread

    def shutdown(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        if self._listener is not None:
            # Linux'ta close() başka thread'deki accept()'i uyandırmaz, shutdown() uyandırır (CI ubuntu'da
            # kapanan ajan yeni bağlantı kabul etmeye devam ediyordu).
            with contextlib.suppress(OSError):
                self._listener.shutdown(socket.SHUT_RDWR)
            self._listener.close()
            self._listener = None
        client = self._client
        if client is not None:
            with contextlib.suppress(OSError):
                client.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                client.close()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._discard_uploads()
        self._driver_pool.shutdown(wait=False, cancel_futures=True)

    def _serve_client(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(HANDSHAKE_TIMEOUT_S)
            greeted = False
            while not self._stop.is_set():
                msg = self._receive(conn)
                msg_id = msg.get("id") if isinstance(msg.get("id"), int) else None
                method = msg.get("method")
                try:
                    if not greeted:
                        if method != "hello":
                            raise RpcError(ErrorCode.UNAUTHORIZED, "el sıkışma gerekli")
                        params = parse_params("hello", msg.get("params"))
                        assert isinstance(params, Hello)
                        if not hmac.compare_digest(params.token, self.token):
                            raise RpcError(ErrorCode.UNAUTHORIZED, "token geçersiz")
                        check_versions(params)
                        if self.clock is not None and params.clock is not None:
                            self.clock.sync(params.clock)
                        welcomed = Welcome(
                            protocol_version=params.protocol_version,
                            schema_version=params.schema_version,
                            tool_version=__version__,
                            platform=self.driver.platform if self.driver else self.platform,
                            capabilities=self.driver.capabilities() if self.driver else frozenset(),
                            agent=AgentInfo(
                                os=host_platform.system(),
                                os_release=host_platform.release(),
                                os_build=host_platform.version(),
                                arch=host_platform.machine(),
                                hostname_hash=hashlib.sha256(host_platform.node().encode()).hexdigest()[:12],
                            ),
                            shared_dir=self.share_dir is not None,
                        )
                        self._send(conn, response(msg_id, dump_result("hello", welcomed)))
                        greeted = True
                        conn.settimeout(self.idle_timeout_s)
                    else:
                        if method == "hello":
                            raise RpcError(ErrorCode.INVALID_REQUEST, "el sıkışma yinelenemez")
                        result = self._dispatch(str(method), msg.get("params"))
                        self._send(conn, response(msg_id, dump_result(str(method), result)))
                except Exception as exc:
                    code, data = error_for(exc)
                    self._send(conn, error_response(msg_id, code, str(exc), data))
                    if not greeted or code is ErrorCode.MESSAGE_TOO_LARGE:
                        break
        except (OSError, RpcError, ValueError):
            pass
        finally:
            conn.close()
            self._client = None
            self._discard_uploads()  # yarım kalan yükleme bir sonraki bağlantıya devretmez
            self._active.release()

    def _dispatch(self, method: str, raw: Any) -> Any:
        params: Any = parse_params(method, raw)
        if method == "configure":
            params = cast(ConfigureParams, params)
            try:
                config = RunConfig.model_validate(params.config)
            except Exception as exc:
                raise RpcError(ErrorCode.INVALID_PARAMS, "configure: geçersiz yapılandırma") from exc
            if self.driver_factory is not None:
                if self.driver is not None:
                    with contextlib.suppress(Exception):
                        self._driver_call("teardown")
                # Fabrika cihaz seçer, gerekirse emülatör açar: sürücü çağrıları gibi işçi thread'inde ve
                # yöntemin üst süresiyle (configure: 900 sn) çalışır.
                factory = self.driver_factory
                artifact = self._resolve_artifact(params.artifact) if params.artifact else None
                self.driver = self._in_pool(
                    "configure", lambda: factory(config, params.master_seed, params.run_id, artifact)
                )
            assert self.driver is not None
            return Configured(platform=self.driver.platform, capabilities=self.driver.capabilities())
        file_methods = {"file_write_begin", "file_write_chunk", "file_write_end", "file_read", "file_release"}
        if method not in file_methods and self.driver is None:
            raise RpcError(ErrorCode.INVALID_REQUEST, "önce configure")
        if method == "file_write_begin":
            params = cast(FileWriteBeginParams, params)
            if len(self._uploads) >= MAX_PENDING_UPLOADS:
                raise RpcError(ErrorCode.INVALID_PARAMS, "yarım kalan yükleme sayısı sınırda")
            file_id = secrets.token_hex(16)
            # Uzantı korunur: adb yalnızca .apk/.apex uzantılı dosyayı kurar (GitHub ajan turu). Ad desenle
            # doğrulandı (klasör ayırıcı yok); yine de yalnızca son uzantı alınır.
            path = self.work_dir / f"{file_id}{Path(params.name).suffix[:16]}"
            self._uploads[file_id] = _Upload(path, path.open("wb"), params.size, params.sha256, params.folder)
            return FileRef(file_id=file_id, size=params.size, sha256=params.sha256)
        if method == "file_write_chunk":
            params = cast(FileWriteChunkParams, params)
            upload = self._uploads.get(params.file_id)
            if upload is None:
                raise RpcError(ErrorCode.FILE_NOT_FOUND, "dosya bulunamadı")
            data = base64.b64decode(params.data_b64, validate=True)
            if upload.written + len(data) > upload.size:
                self._abort_upload(params.file_id)
                raise RpcError(ErrorCode.INVALID_PARAMS, "yükleme bildirilen boyutu aşıyor")
            upload.handle.write(data)
            upload.written += len(data)
            return None
        if method == "file_write_end":
            params = cast(FileIdParams, params)
            upload = self._uploads.pop(params.file_id, None)
            if upload is None:
                raise RpcError(ErrorCode.FILE_NOT_FOUND, "dosya bulunamadı")
            upload.handle.close()
            content = upload.path.read_bytes()
            if len(content) != upload.size or hashlib.sha256(content).hexdigest() != upload.sha256:
                upload.path.unlink(missing_ok=True)
                raise RpcError(ErrorCode.INVALID_PARAMS, "dosya boyutu veya SHA-256 uyuşmuyor")
            self._files[params.file_id] = _extract(upload.path) if upload.folder else upload.path
            return FileRef(file_id=params.file_id, size=upload.size, sha256=upload.sha256)
        if method == "file_read":
            params = cast(FileReadParams, params)
            stored_path = self._files.get(params.file_id)
            if stored_path is None or stored_path.is_dir():
                raise RpcError(ErrorCode.FILE_NOT_FOUND, "dosya bulunamadı")
            with stored_path.open("rb") as stream:
                stream.seek(params.offset)
                chunk = stream.read(params.length)
            return FileChunk(
                data_b64=base64.b64encode(chunk).decode("ascii"),
                eof=len(chunk) < params.length,
            )
        if method == "file_release":
            params = cast(FileIdParams, params)
            released_path = self._files.pop(params.file_id, None)
            if released_path is None:
                raise RpcError(ErrorCode.FILE_NOT_FOUND, "dosya bulunamadı")
            if released_path.is_dir():
                shutil.rmtree(released_path, ignore_errors=True)
            else:
                released_path.unlink(missing_ok=True)
            return None
        if method == "setup":
            params = cast(SetupParams, params)
            artifact = self._resolve_artifact(params.artifact)
            extras = tuple(self._resolve_artifact(p) for p in params.extra_artifacts)
            return self._driver_call(
                "setup",
                TargetSpec(
                    artifact_path=artifact,
                    extra_artifacts=extras,
                    platform=params.platform,
                    app_id=params.app_id,
                    launch_args=params.launch_args,
                ),
                params.network,
            )
        if method == "capture_screenshot":
            params = cast(ScreenshotParams, params)
            directory = self.share_dir / "screens" if self.share_dir else self.work_dir
            directory.mkdir(parents=True, exist_ok=True)
            screenshot_path = (directory / params.name).resolve()
            if not screenshot_path.is_relative_to(directory.resolve()):
                raise RpcError(ErrorCode.INVALID_PARAMS, "ekran görüntüsü dosya adı geçersiz")
            result = self._driver_call("capture_screenshot", screenshot_path)
            if not screenshot_path.is_file() and isinstance(result, Path):
                screenshot_path = result
            content = screenshot_path.read_bytes()
            file_id = secrets.token_hex(16)
            ref = FileRef(file_id=file_id, size=len(content), sha256=hashlib.sha256(content).hexdigest())
            if self.share_dir and screenshot_path.is_relative_to(self.share_dir):
                return ref.model_copy(
                    update={"shared_path": screenshot_path.relative_to(self.share_dir).as_posix()}
                )
            target = self.work_dir / file_id
            target.write_bytes(content)
            self._files[file_id] = target
            return ref
        spec = METHODS[method]
        if spec.driver_method is None:
            raise RpcError(ErrorCode.METHOD_NOT_FOUND, f"bilinmeyen yöntem: {method}")
        args = self._driver_args(method, params)
        return self._driver_call(spec.driver_method, *args)

    def _driver_args(self, method: str, params: Any) -> tuple[Any, ...]:
        if method == "reset_app_state":
            return (params.level,)
        if method in {"watch_strings", "scan_storage"}:
            return (params.values,)
        if method == "perform":
            return (params.action,)
        return ()

    def _resolve_artifact(self, artifact: str) -> Path:
        if artifact in self._files:
            return self._files[artifact]
        if self.share_dir is None or Path(artifact).is_absolute() or ":" in artifact or "\\" in artifact:
            raise RpcError(ErrorCode.INVALID_PARAMS, "yapı dosyası yolu geçersiz")
        candidate = (self.share_dir / artifact).resolve()
        if (
            not candidate.is_relative_to(self.share_dir)
            or ".." in Path(artifact).parts
            or not candidate.exists()
        ):
            raise RpcError(ErrorCode.INVALID_PARAMS, "yapı dosyası yolu paylaşım klasörü dışında")
        return candidate

    def _driver_call(self, name: str, *args: Any) -> Any:
        if self.driver is None:
            raise RpcError(ErrorCode.INVALID_REQUEST, "önce configure")
        driver = self.driver
        return self._in_pool(name, lambda: getattr(driver, name)(*args))

    def _in_pool(self, name: str, fn: Callable[[], Any]) -> Any:
        """Sürücü işini tek işçi thread'inde, yöntemin üst süresiyle çalıştırır."""
        with self._driver_lock:
            if self._driver_future is not None and not self._driver_future.done():
                raise DriverTimeout("önceki sürücü çağrısı hâlâ çalışıyor")
            future = self._driver_pool.submit(fn)
            self._driver_future = future
        limit = call_timeout_s(name, self.call_timeout_s)
        try:
            return future.result(timeout=limit)
        except TimeoutError as exc:
            raise DriverTimeout(f"sürücü çağrısı ({name}) {limit:g} saniyeyi aştı") from exc

    def _abort_upload(self, file_id: str) -> None:
        upload = self._uploads.pop(file_id, None)
        if upload is not None:
            upload.handle.close()
            upload.path.unlink(missing_ok=True)

    def _discard_uploads(self) -> None:
        for file_id in list(self._uploads):
            self._abort_upload(file_id)

    def _receive(self, conn: socket.socket) -> dict[str, Any]:
        header = self._recv_exact(conn, 4)
        try:
            length = frame_length(header, self.max_message_bytes)
        except RpcError as exc:
            self._send(conn, error_response(None, exc.code, str(exc), exc.data))
            raise
        try:
            return decode_body(self._recv_exact(conn, length))
        except RpcError as exc:
            self._send(conn, error_response(None, exc.code, str(exc), exc.data))
            raise

    @staticmethod
    def _recv_exact(conn: socket.socket, length: int) -> bytes:
        data = bytearray()
        while len(data) < length:
            chunk = conn.recv(length - len(data))
            if not chunk:
                raise OSError("bağlantı kapandı")
            data.extend(chunk)
        return bytes(data)

    def _send(self, conn: socket.socket, message: dict[str, Any]) -> None:
        conn.sendall(encode_frame(message, self.max_message_bytes))


def _extract(archive: Path) -> Path:
    """(W11) Yüklenen klasör zip'ini kendi adıyla bir klasöre açar ve zip'i siler."""
    target = archive.with_suffix("")
    try:
        with zipfile.ZipFile(archive) as bundle:
            if sum(item.file_size for item in bundle.infolist()) > MAX_FOLDER_BYTES:
                raise RpcError(ErrorCode.INVALID_PARAMS, "yüklenen klasör 2 GB sınırını aşıyor")
            target.mkdir()
            bundle.extractall(target)  # mutlak yolları ve '..' parçalarını zipfile ayıklar
    except zipfile.BadZipFile as exc:
        raise RpcError(ErrorCode.INVALID_PARAMS, "yüklenen klasör açılamadı") from exc
    finally:
        archive.unlink(missing_ok=True)
    return target


@dataclass
class _Upload:
    path: Path
    handle: BinaryIO
    size: int
    sha256: str
    folder: bool = False
    written: int = 0
