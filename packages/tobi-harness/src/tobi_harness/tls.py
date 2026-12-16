"""Cross-platform TLS certificate initialization for packaged and source Tobi runtimes.

Packaged macOS/Linux PyInstaller binaries built on CI runners inherit OpenSSL's
compile-time default ``OPENSSLDIR`` (for example ``/opt/hostedtoolcache/...``),
which does not exist on end-user machines and breaks HTTPS verification with
``[SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate``.

:func:`configure_tls` resolves certificates in priority order:
  1. Explicit ``SSL_CERT_FILE`` / ``SSL_CERT_DIR`` environment override.
  2. ``truststore.inject_into_ssl()`` (native macOS Security.framework, Windows
     CryptoAPI, or Linux system OpenSSL).
  3. Default OpenSSL verify paths (when present on disk) or Windows native store.
  4. ``certifi.where()`` when available.
  5. Common system CA bundle paths (``/etc/ssl/cert.pem``, etc.).
"""

from __future__ import annotations

import os
import ssl
from pathlib import Path

_SYSTEM_CA_BUNDLES: tuple[str, ...] = (
    "/etc/ssl/cert.pem",
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/ca-bundle.pem",
)

_CONFIGURED_STRATEGY: str | None = None


def _has_default_openssl_store() -> bool:
    if os.name == "nt":
        return True
    try:
        paths = ssl.get_default_verify_paths()
    except Exception:  # noqa: BLE001
        return False
    if paths.cafile and Path(paths.cafile).is_file():
        return True
    if paths.capath:
        cap = Path(paths.capath)
        try:
            if cap.is_dir() and any(cap.iterdir()):
                return True
        except OSError:
            pass
    return False


def configure_tls(*, force: bool = False) -> str:
    """Configure process-wide TLS root certificates idempotently.

    Returns the selected strategy name: ``'env_override'``, ``'truststore'``,
    ``'default'``, ``'certifi'``, ``'system_ca_file'``, or ``'unconfigured'``.
    """
    global _CONFIGURED_STRATEGY
    if _CONFIGURED_STRATEGY is not None and not force:
        return _CONFIGURED_STRATEGY

    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        _CONFIGURED_STRATEGY = "env_override"
        return _CONFIGURED_STRATEGY

    try:
        import truststore  # type: ignore[import-not-found]

        truststore.inject_into_ssl()
        _CONFIGURED_STRATEGY = "truststore"
        return _CONFIGURED_STRATEGY
    except Exception:  # noqa: BLE001
        pass

    if _has_default_openssl_store():
        _CONFIGURED_STRATEGY = "default"
        return _CONFIGURED_STRATEGY

    try:
        import certifi  # type: ignore[import-not-found]

        ca_path = certifi.where()
        if ca_path and Path(ca_path).is_file():
            os.environ["SSL_CERT_FILE"] = ca_path
            _CONFIGURED_STRATEGY = "certifi"
            return _CONFIGURED_STRATEGY
    except Exception:  # noqa: BLE001
        pass

    for cand in _SYSTEM_CA_BUNDLES:
        if Path(cand).is_file():
            os.environ["SSL_CERT_FILE"] = cand
            _CONFIGURED_STRATEGY = "system_ca_file"
            return _CONFIGURED_STRATEGY

    _CONFIGURED_STRATEGY = "unconfigured"
    return _CONFIGURED_STRATEGY


def reset_tls_state_for_tests() -> None:
    """Reset memoized TLS initialization state (unit tests only)."""
    global _CONFIGURED_STRATEGY
    _CONFIGURED_STRATEGY = None


__all__ = ["configure_tls", "reset_tls_state_for_tests"]
