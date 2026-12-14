"""Self-signed test certificates for wss:// (security profile 2).

Two independent CAs are made: ``test_ca`` (install it on the charger) and ``untrusted`` (never
installed, used to check the charger refuses a server it can't verify). Each signs a server
certificate for localhost, 127.0.0.1 and the configured host. Files live in
``certs_dir()\\EVAC-test-ca`` (``%APPDATA%\\Rootline\\certs``, never the program folder) and are
reused until they expire. They are TEST credentials only."""
from __future__ import annotations

import logging
import datetime as dt
import ipaddress
import socket
from pathlib import Path

from rootline_common import timeutil

from .. import paths

log = logging.getLogger(__name__)


def _names(host: str | None) -> list[str]:
    names = ["localhost", "127.0.0.1"]
    for h in (host, socket.gethostname()):
        if h and h not in names and h != "0.0.0.0":  # reviewed-bind: a certificate name, not a bind
            names.append(h)
    return names


def ensure(kind: str = "test_ca", host: str | None = None, folder: Path | None = None) -> dict[str, Path]:
    """Paths of {ca, cert, key} for ``kind`` ('test_ca' or 'untrusted'), created if missing."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    folder = Path(folder or paths.test_ca_dir()) / kind
    folder.mkdir(parents=True, exist_ok=True)
    out = {"ca": folder / "ca.pem", "cert": folder / "server.pem", "key": folder / "server.key"}
    names = _names(host)
    marker = folder / "names.txt"
    if all(p.exists() for p in out.values()) and marker.exists() and marker.read_text() == ",".join(names):
        try:
            cert = x509.load_pem_x509_certificate(out["cert"].read_bytes())
            if cert.not_valid_after_utc > timeutil.now().astimezone(dt.timezone.utc) + dt.timedelta(days=7):
                return out
        except Exception:
            log.debug("an unreadable or expiring test CA is made again below", exc_info=True)  # reviewed

    now = timeutil.now().astimezone(dt.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"EVAC Testing {kind} (TEST ONLY)"),
                         x509.NameAttribute(NameOID.ORGANIZATION_NAME, "EVAC Testing")])
    ca_cert = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
               .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=825))
               .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                            content_commitment=False, key_encipherment=False, data_encipherment=False,
                                            key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
               .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    alt: list[x509.GeneralName] = []
    for n in names:
        try:
            alt.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            alt.append(x509.DNSName(n))
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=397))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(ca_key, hashes.SHA256()))
    out["ca"].write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    out["cert"].write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    out["key"].write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
    marker.write_text(",".join(names))
    return out
