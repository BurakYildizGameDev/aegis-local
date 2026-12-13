"""Backend'i HTTP (8000) ve HTTPS (8443) üzerinden birlikte sunar; iki port aynı veriyi paylaşır.

    uv run python serve.py [--http-port 8000] [--https-port 8443]

HTTPS sertifikası her açılışta üretilir ve kendi imzalıdır (geliştirme sunucularındaki yaygın durum):
AegisLocal'da `network.upstream_insecure: true` gerekir. Yalnızca 127.0.0.1 dinlenir.
"""

import argparse
import asyncio
import datetime as dt
import ipaddress
import tempfile
from pathlib import Path

import uvicorn
from app import create_app
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

HOST = "127.0.0.1"


def write_certificate(path: Path) -> None:
    """Anahtar + sertifika tek PEM dosyasında (localhost, 127.0.0.1, 10.0.2.2)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "AegisTarget backend")])
    now = dt.datetime.now(dt.UTC)
    hosts = [x509.DNSName("localhost")]
    hosts += [x509.IPAddress(ipaddress.ip_address(ip)) for ip in (HOST, "10.0.2.2")]
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName(hosts), critical=False)
        .sign(key, hashes.SHA256())
    )
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )


async def serve(http_port: int, https_port: int, pem: Path) -> None:
    app = create_app()
    plain = uvicorn.Server(uvicorn.Config(app, host=HOST, port=http_port))
    secure = uvicorn.Server(uvicorn.Config(app, host=HOST, port=https_port, ssl_certfile=pem))
    await asyncio.gather(plain.serve(), secure.serve())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--http-port", type=int, default=8000)
    parser.add_argument("--https-port", type=int, default=8443)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        pem = Path(folder) / "server.pem"
        write_certificate(pem)
        asyncio.run(serve(args.http_port, args.https_port, pem))


if __name__ == "__main__":
    main()
