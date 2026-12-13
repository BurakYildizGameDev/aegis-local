"""Proxy CA'sını yalnızca hedef uygulamaya sistem CA'sı gibi göstermek — TDD-2 §7.3, ADR 0031.

Root'lu emülatörde (`su 0`) CA deposunun bellekteki bir kopyasına proxy CA'sı eklenir ve kopya, hedef
uygulamanın süreçlerinin mount ad alanına bağlanır. Uygulama değişmez: release build'in HTTPS'i de görülür.

- Sistem bölümüne yazılmaz ve yeniden başlatma gerekmez; cihaz yeniden başlayınca iz kalmaz.
- Zygote'a ya da bütün cihaza bağlanmaz: yoksa Google servisleri de CA'ya güvenir, trafikleri çözülür ve
  hedef uygulamanınki sanılırdı (ADR 0029: çözülen HTTPS = hedef uygulama).
- `adb root` kullanılmaz: kabuk root olunca `am` ve `content` izin denetimlerini atlar, bileşen testleri
  yanlış sonuç verirdi.

Süreçler cihazdaki küçük bir izleyiciyle yakalanır: `am_proc_start` olayı süreç doğduktan 13–37 ms sonra
gelir, uygulamanın ilk kodu ~100 ms'de çalışır (API 34'te ölçüldü).
"""

from __future__ import annotations

import hashlib
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from aegis.core.errors import DriverError
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_state import CA_MOUNT, DeviceStateGuard

CERTS = f"{CA_MOUNT}/certs"
PID_FILE = f"{CA_MOUNT}/watcher.pid"
READY_TIMEOUT_S = 10.0
NEEDS_ROOT = (
    "network.ca_strategy: system_store_root root'lu emülatör ister (Google APIs imajı; Google Play "
    "imajında ve sıradan telefonda çalışmaz). Debug build için `debug_overrides` kullanın: aegis cert export"
)

# $1: CA dosyasının adı, $2: PEM içeriği
_PREPARE = f"""
set -e
src=/apex/com.android.conscrypt/cacerts
[ -d "$src" ] || src=/system/etc/security/cacerts
label=$(ls -Zd "$src" | cut -d' ' -f1)
mkdir -p {CA_MOUNT}
mount -t tmpfs -o mode=755 tmpfs {CA_MOUNT}
mkdir {CERTS}
cp "$src"/* {CERTS}/
printf '%s\\n' "$2" > {CERTS}/"$1"
chmod 755 {CERTS}
chmod 644 {CERTS}/*
chcon "$label" {CERTS} {CERTS}/*
echo "$src"
"""

# "[0,9602,10282,com.x,…]" → süreç kimliği, yalnızca üçüncü alan (uid) tutuyorsa. Satırda düz metin aramak,
# PID'si hedefin uid'sine eşit olan başka bir uygulamaya da CA'yı bağlardı.
_MATCH = """
match() {
  rest=${1#*,}; p=${rest%%,*}; rest=${rest#*,}
  [ "${rest%%,*}" = "$2" ] && echo "$p"
}
"""

# $1: uygulamanın uid'si, $2: CA deposunun yolu
_WATCH = (
    _MATCH
    + f"""
echo $$ > {PID_FILE}
inject() {{
  parent=$(grep -m1 '^PPid:' /proc/$1/status | tr -dc 0-9)
  n=0
  # Süreç zygote'un ad alanından ayrılmadan bağlamak zygote'u (ve sonraki bütün uygulamaları) değiştirirdi.
  while [ "$(readlink /proc/$1/ns/mnt)" = "$(readlink /proc/$parent/ns/mnt)" ]; do
    n=$((n+1)); [ $n -gt 200 ] && {{ echo "fail $1 ad alanı ayrılmadı"; return; }}; sleep 0.005
  done
  grep -q " $dst " /proc/$1/mountinfo && return
  if out=$(nsenter --mount=/proc/$1/ns/mnt -- /system/bin/mount --bind {CERTS} "$dst" 2>&1)
  then echo "ok $1"; else echo "fail $1 $out"; fi
}}
uid=$1; dst=$2
for p in $(pgrep -u $uid); do inject $p; done
echo ready
logcat -b events -v raw -T 1 -s am_proc_start | while IFS= read -r line; do
  p=$(match "$line" $uid) && inject $p
done
"""
)


def subject_hash_old(pem: bytes) -> str:
    """OpenSSL `x509 -subject_hash_old`: Android'in CA dosya adı (konunun MD5'i; güvenlik için değil)."""
    from cryptography import x509

    subject = x509.load_pem_x509_certificate(pem).subject.public_bytes()
    digest = hashlib.md5(subject, usedforsecurity=False).digest()
    return f"{int.from_bytes(digest[:4], 'little'):08x}"


class SystemCa:
    def __init__(self, adb: AdbClient, guard: DeviceStateGuard, ca_cert: Path) -> None:
        self.adb = adb
        self.guard = guard
        self.ca_cert = ca_cert
        self._store: str | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._lines: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        self._announced = False

    @staticmethod
    def check_root(adb: AdbClient) -> None:
        """Cihazda hiçbir şey değiştirilmeden önce çağrılır."""
        result = adb.shell("su", "0", "id", "-u", check=False)
        if result.stdout.strip() != "0":
            raise DriverError(NEEDS_ROOT)

    def start(self, uid: int) -> None:
        """Depoyu hazırlar (ilk çağrıda) ve izleyiciyi başlatır; uygulama bundan SONRA başlatılmalı."""
        if self._store is None:
            pem = self.ca_cert.read_bytes()
            self.guard.record_ca_mount()
            out = self._root(_PREPARE, f"{subject_hash_old(pem)}.0", pem.decode("ascii").strip())
            self._store = out.splitlines()[-1].strip()
        self.stop_watcher()
        self._lines = queue.SimpleQueue()
        self._process = self.adb.popen_stream("su", "0", "sh", "-c", _WATCH, "sh", str(uid), self._store)
        threading.Thread(target=self._read, args=(self._process, self._lines), daemon=True).start()
        self._wait_ready()

    def stop_watcher(self) -> None:
        if self._process is None:
            return
        self.guard.stop_ca_watcher()
        self._process.kill()
        self._process.wait(5)
        self._process = None

    def notices(self) -> list[dict[str, Any]]:
        """İlk başarılı bağlama, her hata ve izleyicinin ölmesi."""
        out: list[dict[str, Any]] = []
        while not self._lines.empty():
            line = self._lines.get()
            if line is None:
                out.append({"name": "ca_watcher_stopped"})
            elif line.startswith("fail "):
                out.append({"name": "ca_injection_failed", "error": line[5:300]})
            elif line.startswith("ok ") and not self._announced:
                self._announced = True
                out.append({"name": "ca_injected", "store": self._store})
        return out

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    # ------------------------------------------------------------ yardımcılar
    def _root(self, script: str, *args: str) -> str:
        return self.adb.shell("su", "0", "sh", "-c", script, "sh", *args).stdout

    def _wait_ready(self) -> None:
        seen: list[str] = []
        deadline = time.monotonic() + READY_TIMEOUT_S
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                line = self._lines.get(timeout=remaining)
            except queue.Empty:
                break
            if line == "ready":
                for kept in seen:
                    self._lines.put(kept)
                return
            if line is None:
                break
            seen.append(line)
        raise DriverError("CA izleyicisi başlamadı: " + ("; ".join(seen)[-300:] or "yanıt yok"))

    @staticmethod
    def _read(process: subprocess.Popen[bytes], lines: queue.SimpleQueue[str | None]) -> None:
        assert process.stdout is not None
        for raw in process.stdout:
            lines.put(raw.decode("utf-8", errors="replace").strip())
        lines.put(None)
