"""Uygulamayı proxy'ye yönlendirme (W13, ADR 0050): yalnız başlatılan sürecin ortamı ve komut satırı değişir.
Sistem proxy ayarına, kayıt defterine ve sertifika deposuna dokunulmaz; yönetici hakkı gerekmez."""

from __future__ import annotations

from pathlib import Path

from aegis.core.models import NetworkSpec
from aegis.drivers.windows import jab

WEBVIEW2_ARGS_ENV = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"
# Chromium dağıtımlarının (Electron, CEF, NW.js) programın yanına koyduğu kaynak dosyaları.
CHROMIUM_FILES = ("chrome_100_percent.pak", "resources/app.asar", "libcef.dll")


def is_chromium_app(exe: Path) -> bool:
    return any((exe.parent / name).is_file() for name in CHROMIUM_FILES)


def proxy_launch(network: NetworkSpec, exe: Path | None) -> tuple[tuple[str, ...], dict[str, str]]:
    """(ek argümanlar, ek ortam). Boş `NO_PROXY` devralınan istisnaları kaldırır."""
    address = f"{network.proxy_host}:{network.proxy_port}"
    url = f"http://{address}"
    # `<-loopback>`: Chromium yerel sunuculara giden isteği varsayılan olarak proxy'ye vermez.
    chromium = (f"--proxy-server={address}", "--proxy-bypass-list=<-loopback>")
    host, port = network.proxy_host, network.proxy_port
    java = (
        f"-Dhttp.proxyHost={host} -Dhttp.proxyPort={port} "
        f"-Dhttps.proxyHost={host} -Dhttps.proxyPort={port} -Dhttp.nonProxyHosts="
    )
    env = {
        "HTTP_PROXY": url,
        "HTTPS_PROXY": url,
        "ALL_PROXY": url,
        "NO_PROXY": "",
        WEBVIEW2_ARGS_ENV: " ".join(chromium),
        jab.JAVA_TOOL_OPTIONS: java,
    }
    if network.ca_cert_path is not None:  # Node varsayılan köklere ekler; diğer uygulamaların kökü değişmez
        env["NODE_EXTRA_CA_CERTS"] = str(network.ca_cert_path)
    return (chromium if exe is not None and is_chromium_app(exe) else ()), env


def merge_env(*parts: dict[str, str]) -> dict[str, str]:
    """Aynı değişkene yazan parçalar (WebView2, Java) boşlukla birleşir."""
    merged: dict[str, str] = {}
    for part in parts:
        for key, value in part.items():
            merged[key] = f"{merged[key]} {value}" if merged.get(key) else value
    return merged
