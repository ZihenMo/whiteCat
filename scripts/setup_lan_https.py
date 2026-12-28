#!/usr/bin/env python3
"""Generate a local LAN Root CA + TLS server certificate for iPhone Safari getUserMedia() mic access.

Apple iOS requires TLS leaf certificates to have validity <= 825 days and explicit Subject Alternative
Names (SAN) matching the LAN IP address. Install & trust `certs/baimao_root_ca.crt` once on iPhone.
"""

from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.1.1", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def generate_certs(out_dir: Path, extra_ips: list[str], *, force_new_ca: bool = False) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)

    ca_key_path = out_dir / "baimao_root_ca.key"
    ca_cert_path = out_dir / "baimao_root_ca.crt"

    # 1. Reuse existing Root CA by default so already-trusted iPhones stay valid when adding SANs
    if not force_new_ca and ca_key_path.exists() and ca_cert_path.exists():
        ca_key = serialization.load_pem_private_key(ca_key_path.read_bytes(), password=None)
        ca_cert = x509.load_pem_x509_certificate(ca_cert_path.read_bytes())
        reused_ca = True
    else:
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        ca_name = x509.Name(
            [
                x509.NameAttribute(NameOID.COUNTRY_NAME, "CN"),
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "BaiMao Local Home AI"),
                x509.NameAttribute(NameOID.COMMON_NAME, "BaiMao Local Root CA"),
            ]
        )
        ca_cert = (
            x509.CertificateBuilder()
            .subject_name(ca_name)
            .issuer_name(ca_name)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    key_encipherment=False,
                    content_commitment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .sign(ca_key, hashes.SHA256())
        )
        ca_key_path.write_bytes(
            ca_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption(),
            )
        )
        ca_cert_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
        reused_ca = False

    # 2. Server leaf certificate (800 days <= Apple 825-day limit)
    srv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    raw_host = socket.gethostname().strip()
    base_host = raw_host.removesuffix(".local")
    dns_names = sorted(
        {
            "localhost",
            base_host,
            base_host.lower(),
            f"{base_host}.local",
            f"{base_host.lower()}.local",
        }
    )
    ips = sorted({"127.0.0.1", detect_lan_ip(), *extra_ips})
    san_entries: list[x509.GeneralName] = [x509.DNSName(name) for name in dns_names]
    for ip_str in ips:
        try:
            san_entries.append(x509.IPAddress(ipaddress.ip_address(ip_str)))
        except ValueError:
            san_entries.append(x509.DNSName(ip_str))

    srv_name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "BaiMao Companion"),
            x509.NameAttribute(NameOID.COMMON_NAME, f"{base_host.lower()}.local"),
        ]
    )
    srv_cert = (
        x509.CertificateBuilder()
        .subject_name(srv_name)
        .issuer_name(ca_cert.subject)
        .public_key(srv_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=800))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    (out_dir / "lan.key").write_bytes(
        srv_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    (out_dir / "lan.crt").write_bytes(srv_cert.public_bytes(serialization.Encoding.PEM))

    lan_ip = detect_lan_ip()
    print(f"[OK] {'Reused Root CA and re-issued' if reused_ca else 'Generated'} LAN certificates in {out_dir}")
    print(f"     SAN DNS: {', '.join(dns_names)}")
    print(f"     SAN IPs: {', '.join(ips)}")
    print("\niPhone Safari 首次信任步骤（只需做一次，永久离线有效）：")
    print(
        f"  1. 在 iPhone Safari 打开: http://{base_host.lower()}.local:8686/api/certs/root-ca "
        f"(或 http://{lan_ip}:8686/api/certs/root-ca)"
    )
    print("  2. 允许下载描述文件 -> 设置 -> 已下载描述文件 -> 安装「BaiMao Local Root CA」")
    print("  3. 设置 -> 通用 -> 关于本机 -> 证书信任设置 -> 开启「BaiMao Local Root CA」完全信任")
    print(
        f"  4. Safari 打开 https://{base_host.lower()}.local:8443 （或 https://{lan_ip}:8443）"
        "并「添加到主屏幕」即可永久使用！"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate local LAN HTTPS certificates for BaiMao")
    parser.add_argument("--ip", action="append", default=[], help="Additional LAN IP or hostname to include")
    parser.add_argument("--out", default="certs", help="Output directory (default: certs)")
    parser.add_argument("--force-new-ca", action="store_true", help="Regenerate Root CA even if one exists")
    args = parser.parse_args()
    generate_certs(Path(args.out).resolve(), args.ip, force_new_ca=args.force_new_ca)


if __name__ == "__main__":
    main()
