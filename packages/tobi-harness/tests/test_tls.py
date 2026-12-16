"""Tests for cross-platform TLS trust store initialization."""

from __future__ import annotations

import builtins
import os
import sys
import types
from pathlib import Path

import pytest

from tobi_harness import tls


def test_configure_tls_respects_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    tls.reset_tls_state_for_tests()
    monkeypatch.setenv("SSL_CERT_FILE", "/custom/ca.pem")
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)

    assert tls.configure_tls() == "env_override"
    assert os.environ["SSL_CERT_FILE"] == "/custom/ca.pem"
    tls.reset_tls_state_for_tests()


def test_configure_tls_uses_truststore_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    tls.reset_tls_state_for_tests()
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)

    called: list[bool] = []
    fake_mod = types.ModuleType("truststore")
    fake_mod.inject_into_ssl = lambda: called.append(True)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "truststore", fake_mod)

    assert tls.configure_tls() == "truststore"
    assert called == [True]
    tls.reset_tls_state_for_tests()


def test_configure_tls_falls_back_to_system_ca_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tls.reset_tls_state_for_tests()
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)

    orig_import = builtins.__import__

    def _block_truststore_and_certifi(name: str, *args: object, **kwargs: object) -> object:
        if name in {"truststore", "certifi"}:
            raise ImportError(f"blocked {name}")
        return orig_import(name, *args, **kwargs)  # type: ignore[arg-type]

    ca_file = tmp_path / "cert.pem"
    ca_file.write_text(
        "-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n", encoding="utf-8"
    )

    monkeypatch.setattr(builtins, "__import__", _block_truststore_and_certifi)
    monkeypatch.setattr(tls, "_has_default_openssl_store", lambda: False)
    monkeypatch.setattr(tls, "_SYSTEM_CA_BUNDLES", (str(ca_file),))

    assert tls.configure_tls() == "system_ca_file"
    assert os.environ["SSL_CERT_FILE"] == str(ca_file)
    tls.reset_tls_state_for_tests()
