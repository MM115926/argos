"""TLS trust for Python on Windows when HTTPS is intercepted (antivirus software and similar).

Requests and curl_cffi read certifi, not the Windows store, so with a product that re-signs HTTPS
they fail with "unable to get local issuer certificate". This module builds a combined PEM
(certifi + Windows ROOT + CA) and points the environment variables at it.

Usage: import it BEFORE any networking library:

    import tls_bootstrap
    tls_bootstrap.install()

Never use verify=False: it hides the problem and breaks other things.
"""

from __future__ import annotations

import os
import ssl
from pathlib import Path

_DIR = Path(os.environ.get("TLS_BUNDLE_DIR", Path.home() / ".cache" / "tls-bootstrap"))
BUNDLE_PATH = _DIR / "ca-bundle.pem"
_ENV_VARS = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")


def _windows_store_pems() -> list[str]:
    if not hasattr(ssl, "enum_certificates"):
        return []
    pems: list[str] = []
    seen: set[bytes] = set()
    for store in ("ROOT", "CA"):
        try:
            entries = ssl.enum_certificates(store)
        except (OSError, PermissionError):
            continue
        for der, _enc, trust in entries:
            # trust == True: every use; set of OIDs: specific uses; empty set: explicitly
            # distrusted certificate, not added.
            if trust is not True and not trust:
                continue
            if der in seen:
                continue
            seen.add(der)
            try:
                pems.append(ssl.DER_cert_to_PEM_cert(der))
            except ValueError:
                continue
    return pems


def build_bundle(force: bool = False) -> Path:
    """Create (or reuse) the combined PEM. force=True rebuilds it (re-issued root)."""
    if BUNDLE_PATH.exists() and not force:
        return BUNDLE_PATH
    import certifi

    BUNDLE_PATH.parent.mkdir(parents=True, exist_ok=True)
    parts = [Path(certifi.where()).read_text(encoding="utf-8")]
    parts.extend(_windows_store_pems())
    BUNDLE_PATH.write_text("\n".join(parts), encoding="utf-8")
    return BUNDLE_PATH


def install(force: bool = False) -> Path:
    path = build_bundle(force=force)
    for var in _ENV_VARS:
        os.environ[var] = str(path)
    return path


if __name__ == "__main__":
    p = install(force=True)
    n = p.read_text(encoding="utf-8").count("-----BEGIN CERTIFICATE-----")
    print(f"{p}: {n} certificates")
