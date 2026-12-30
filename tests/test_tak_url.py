#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Copyright Sensors & Signals LLC https://www.snstac.com/
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at http://www.apache.org/licenses/LICENSE-2.0

"""Tests for tak:// URL parsing and cert cache helpers."""

import asyncio
import os
import stat
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest import mock

try:
    from unittest.mock import AsyncMock
except ImportError:
    # Python < 3.8: keep __call__ sync so MagicMock records calls / fires side_effect
    class AsyncMock(mock.MagicMock):
        def __call__(self, *args, **kwargs):
            super().__call__(*args, **kwargs)
            ret = self.return_value

            async def _coro():
                return ret

            return _coro()


import pytest

import pytak
from pytak.client_functions import (
    parse_tak_url,
    _cert_cache_paths,
    _cert_cache_server_fingerprint_path,
    _legacy_cert_cache_paths,
    _cached_cert_valid,
    _write_private_passphrase,
    resolve_tak_url,
)


@pytest.fixture(autouse=True)
def _disable_live_server_fingerprint():
    """Keep unit tests from opening network sockets unless a test opts in."""
    with mock.patch(
        "pytak.client_functions._server_cert_fingerprint_async",
        new=AsyncMock(return_value=None),
    ):
        yield


# ---------------------------------------------------------------------------
# parse_tak_url
# ---------------------------------------------------------------------------


def test_parse_tak_url_full():
    url = "tak://com.atakmap.app/enroll?host=tak.example.com:8089&username=alice&token=supersecrettoken"
    result = parse_tak_url(url)
    assert result["hostname"] == "tak.example.com"
    assert result["port"] == 8089
    assert result["username"] == "alice"
    assert result["token"] == "supersecrettoken"
    assert result["explicit_port"] is True


def test_parse_tak_url_no_port():
    url = "tak://com.atakmap.app/enroll?host=tak.example.com&username=bob&token=mytoken"
    result = parse_tak_url(url)
    assert result["hostname"] == "tak.example.com"
    assert result["port"] == pytak.DEFAULT_TAK_STREAMING_PORT
    assert result["username"] == "bob"
    assert result["explicit_port"] is False


def test_parse_tak_url_default_port_value():
    assert pytak.DEFAULT_TAK_STREAMING_PORT == 8089


def test_parse_tak_url_bad_scheme():
    with pytest.raises(ValueError, match="tak://"):
        parse_tak_url("https://tak.example.com/enroll?host=x&username=u&token=t")


def test_parse_tak_url_missing_username():
    with pytest.raises(ValueError, match="username"):
        parse_tak_url("tak://com.atakmap.app/enroll?host=tak.example.com&token=t")


def test_parse_tak_url_missing_token():
    with pytest.raises(ValueError, match="token"):
        parse_tak_url("tak://com.atakmap.app/enroll?host=tak.example.com&username=u")


def test_parse_tak_url_missing_host():
    with pytest.raises(ValueError, match="host"):
        parse_tak_url("tak://com.atakmap.app/enroll?username=u&token=t")


def test_parse_tak_url_url_encoded_values():
    url = "tak://com.atakmap.app/enroll?host=tak.example.com%3A8089&username=alice%40org&token=tok"
    result = parse_tak_url(url)
    assert result["hostname"] == "tak.example.com"
    assert result["port"] == 8089
    assert result["username"] == "alice@org"
    assert result["explicit_port"] is True


# ---------------------------------------------------------------------------
# _cert_cache_paths / _legacy_cert_cache_paths
# ---------------------------------------------------------------------------


def test_cert_cache_paths_share_enrollment_across_ports():
    """The transport port does not change the enrollment identity."""
    p12_a, pass_a = _cert_cache_paths("tak.example.com", 8089, "alice")
    p12_b, pass_b = _cert_cache_paths("tak.example.com", 8443, "alice")
    assert p12_a == p12_b
    assert pass_a == pass_b


def test_cert_cache_paths_includes_username():
    """New key format should differ when username differs."""
    p12_a, _ = _cert_cache_paths("tak.example.com", 8089, "alice")
    p12_b, _ = _cert_cache_paths("tak.example.com", 8089, "bob")
    assert p12_a != p12_b


def test_cert_cache_paths_hash_length():
    """New key should have a 32-char hex prefix."""
    p12, _ = _cert_cache_paths("tak.example.com", 8089, "alice")
    basename = os.path.basename(p12)
    key_part = basename.replace(".p12", "")
    assert len(key_part) == 32
    assert all(c in "0123456789abcdef" for c in key_part)


def test_legacy_cert_cache_paths_hash_length():
    """Legacy key should have a 16-char hex prefix."""
    p12, _ = _legacy_cert_cache_paths("tak.example.com", "alice")
    basename = os.path.basename(p12)
    key_part = basename.replace(".p12", "")
    assert len(key_part) == 16
    assert all(c in "0123456789abcdef" for c in key_part)


def test_cert_cache_paths_new_vs_legacy_differ():
    """New and legacy keys for the same host+user should differ (more entropy)."""
    p12_new, _ = _cert_cache_paths("tak.example.com", 8089, "alice")
    p12_leg, _ = _legacy_cert_cache_paths("tak.example.com", "alice")
    assert p12_new != p12_leg


def test_cert_cache_server_fingerprint_path():
    p12 = "/tmp/pytak-cache/example.p12"
    assert _cert_cache_server_fingerprint_path(p12) == "/tmp/pytak-cache/example.server"


# ---------------------------------------------------------------------------
# _cached_cert_valid
# ---------------------------------------------------------------------------


def test_cached_cert_valid_missing_file():
    assert _cached_cert_valid("/nonexistent/path.p12", "pass") is False


def test_cached_cert_valid_bad_passphrase(tmp_path):
    p12 = tmp_path / "cert.p12"
    p12.write_bytes(b"not a real p12")
    assert _cached_cert_valid(str(p12), "wrongpass") is False


def test_cached_cert_valid_with_real_cert(tmp_path):
    """Generate a real (self-signed) cert, serialize to p12, and validate."""
    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + timedelta(days=365))
        .sign(key, hashes.SHA256())
    )

    passphrase = "testpass"
    p12_data = pkcs12.serialize_key_and_certificates(
        name=b"test",
        key=key,
        cert=cert,
        cas=None,
        encryption_algorithm=serialization.BestAvailableEncryption(passphrase.encode()),
    )
    p12_path = str(tmp_path / "cert.p12")
    with open(p12_path, "wb") as f:
        f.write(p12_data)

    assert _cached_cert_valid(p12_path, passphrase) is True


def test_cached_cert_valid_expired(tmp_path):
    """Cert that expires in 3 days is invalid with default 7-day buffer."""
    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=30))
        .not_valid_after(now + timedelta(days=3))  # expires in 3 days
        .sign(key, hashes.SHA256())
    )

    passphrase = "testpass"
    p12_data = pkcs12.serialize_key_and_certificates(
        name=b"test",
        key=key,
        cert=cert,
        cas=None,
        encryption_algorithm=serialization.BestAvailableEncryption(passphrase.encode()),
    )
    p12_path = str(tmp_path / "cert.p12")
    with open(p12_path, "wb") as f:
        f.write(p12_data)

    # default buffer is 7 days → cert expiring in 3 days should be invalid
    assert _cached_cert_valid(p12_path, passphrase) is False
    # but with a 2-day buffer it's still valid
    assert _cached_cert_valid(p12_path, passphrase, buffer_days=2) is True


# ---------------------------------------------------------------------------
# resolve_tak_url
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_tak_url_enrolls_when_no_cache(tmp_path):
    """resolve_tak_url should enroll and write cert when cache is empty."""
    url = "tak://com.atakmap.app/enroll?host=tak.example.com:8089&username=alice&token=secret"

    mock_p12 = tmp_path / "cert.p12"

    def fake_enroll(*a, **kw):
        Path(kw["output_path"]).write_bytes(b"fakep12data")
        return None

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(mock_p12), str(tmp_path / "cert.pass")),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid", return_value=True
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=AsyncMock(side_effect=fake_enroll),
    ):
        result = await resolve_tak_url(url)

    assert result["COT_URL"] == "tls://tak.example.com:8089"
    assert result["PYTAK_TLS_CLIENT_CERT"] == str(mock_p12)
    assert result["PYTAK_TLS_DONT_VERIFY"] == "1"
    assert result["PYTAK_TLS_DONT_CHECK_HOSTNAME"] == "1"
    assert "PYTAK_TLS_CERT_ENROLLMENT_PASSPHRASE" in result


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
@pytest.mark.asyncio
@pytest.mark.parametrize("preexisting", [False, True])
async def test_enrollment_passphrase_is_private_before_chmod(tmp_path, preexisting):
    """Both a new file and a reused filename stay private without chmod."""
    p12_path = tmp_path / "cert.p12"
    pass_path = tmp_path / "cert.pass"
    if preexisting:
        pass_path.write_text("stale")
        pass_path.chmod(0o644)

    async def fake_enroll(*args, **kwargs):
        Path(kwargs["output_path"]).write_bytes(b"fakep12data")

    old_umask = os.umask(0o022)
    try:
        with mock.patch(
            "pytak.client_functions._cert_cache_paths",
            return_value=(str(p12_path), str(pass_path)),
        ), mock.patch(
            "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
            new=fake_enroll,
        ), mock.patch("os.chmod"), mock.patch(
            "pytak.client_functions._cached_cert_valid", return_value=True
        ):
            result = await resolve_tak_url(
                "tak://com.atakmap.app/enroll?host=tak.example.com"
                "&username=alice&token=fake"
            )
    finally:
        os.umask(old_umask)

    assert pass_path.read_text() == result["PYTAK_TLS_CERT_ENROLLMENT_PASSPHRASE"]
    assert stat.S_IMODE(pass_path.stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".pytak-pass-*"))


@pytest.mark.asyncio
async def test_enrollment_passphrase_does_not_follow_symlink(tmp_path):
    """A stale cache symlink must not overwrite an outside file."""
    p12_path = tmp_path / "cert.p12"
    pass_path = tmp_path / "cert.pass"
    outside = tmp_path / "outside.txt"
    outside.write_text("untouched")
    try:
        pass_path.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")

    async def fake_enroll(*args, **kwargs):
        Path(kwargs["output_path"]).write_bytes(b"fakep12data")

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(p12_path), str(pass_path)),
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=fake_enroll,
    ), mock.patch("pytak.client_functions._cached_cert_valid", return_value=True):
        result = await resolve_tak_url(
            "tak://com.atakmap.app/enroll?host=tak.example.com"
            "&username=alice&token=fake"
        )

    assert outside.read_text() == "untouched"
    assert not pass_path.is_symlink()
    assert pass_path.read_text() == result["PYTAK_TLS_CERT_ENROLLMENT_PASSPHRASE"]
    assert not list(tmp_path.glob(".pytak-pass-*"))


def test_private_passphrase_replace_failure_preserves_old_file(tmp_path):
    """A failed replacement must not leave a partial secret or temp file."""
    pass_path = tmp_path / "cert.pass"
    pass_path.write_text("old passphrase")
    with mock.patch("pytak.client_functions.os.replace", side_effect=OSError("boom")):
        with pytest.raises(OSError, match="boom"):
            _write_private_passphrase(str(pass_path), "new passphrase")

    assert pass_path.read_text() == "old passphrase"
    assert not list(tmp_path.glob(".pytak-pass-*"))


@pytest.mark.asyncio
async def test_resolve_tak_url_uses_cached_cert(tmp_path):
    """resolve_tak_url should skip enrollment when a valid cached cert exists."""
    url = "tak://com.atakmap.app/enroll?host=tak.example.com&username=bob&token=tok"

    mock_p12 = tmp_path / "cert.p12"
    mock_p12.write_bytes(b"fakep12data")
    mock_pass = tmp_path / "cert.pass"
    mock_pass.write_text("stored_passphrase")

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(mock_p12), str(mock_pass)),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid", return_value=True
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment"
    ) as mock_enroll:
        result = await resolve_tak_url(url)
        mock_enroll.assert_not_called()

    assert (
        result["COT_URL"]
        == f"wss://tak.example.com:{pytak.DEFAULT_MARTI_PORT}{pytak.DEFAULT_WS_PATH}"
    )
    assert result["PYTAK_TLS_CERT_ENROLLMENT_PASSPHRASE"] == "stored_passphrase"


@pytest.mark.asyncio
async def test_resolve_tak_url_defaults_to_wss_8446_when_no_port(tmp_path):
    """resolve_tak_url should prefer the 8446 WebSocket/Marti listener by default."""
    url = (
        "tak://com.atakmap.app/enroll?host=tak.example.com&username=alice&token=secret"
    )

    mock_p12 = tmp_path / "cert.p12"

    def fake_enroll(*a, **kw):
        Path(kw["output_path"]).write_bytes(b"fakep12data")
        return None

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(mock_p12), str(tmp_path / "cert.pass")),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid", return_value=True
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=AsyncMock(side_effect=fake_enroll),
    ):
        result = await resolve_tak_url(url)

    assert (
        result["COT_URL"]
        == f"wss://tak.example.com:{pytak.DEFAULT_MARTI_PORT}{pytak.DEFAULT_WS_PATH}"
    )


@pytest.mark.asyncio
async def test_resolve_tak_url_raises_when_enrollment_fails(tmp_path):
    """resolve_tak_url raises RuntimeError if enrollment doesn't produce a cert."""
    url = "tak://com.atakmap.app/enroll?host=tak.example.com&username=alice&token=tok"

    missing_p12 = str(tmp_path / "missing.p12")

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(missing_p12, str(tmp_path / "missing.pass")),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid", return_value=False
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=AsyncMock(),  # does nothing → file never written
    ):
        with pytest.raises(RuntimeError, match="enrollment failed"):
            await resolve_tak_url(url)


@pytest.mark.asyncio
async def test_resolve_tak_url_legacy_fallback(tmp_path):
    """resolve_tak_url falls back to a legacy-keyed cert when the new key is absent."""
    url = "tak://com.atakmap.app/enroll?host=tak.example.com:8089&username=alice&token=secret"

    # New-key paths point to files that don't exist
    new_p12 = str(tmp_path / "new.p12")
    new_pass = str(tmp_path / "new.pass")

    # Legacy-key paths point to existing files
    legacy_p12 = tmp_path / "legacy.p12"
    legacy_pass = tmp_path / "legacy.pass"
    legacy_p12.write_bytes(b"fakep12data")
    legacy_pass.write_text("stored_passphrase")

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(new_p12, new_pass),
    ), mock.patch(
        "pytak.client_functions._legacy_cert_cache_paths",
        return_value=(str(legacy_p12), str(legacy_pass)),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid", return_value=True
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment"
    ) as mock_enroll:
        result = await resolve_tak_url(url)
        # enrollment should NOT be called - legacy cert is reused
        mock_enroll.assert_not_called()

    # Should have used the legacy cert
    assert result["PYTAK_TLS_CLIENT_CERT"] == str(legacy_p12)
    assert result["PYTAK_TLS_CERT_ENROLLMENT_PASSPHRASE"] == "stored_passphrase"


@pytest.mark.asyncio
@pytest.mark.parametrize("backfilled_sidecar", [False, True])
async def test_legacy_cache_migrates_with_readable_fingerprint(
    tmp_path, backfilled_sidecar
):
    """A legacy cache's sidecar does not prove client authentication succeeded."""
    url = (
        "tak://com.atakmap.app/enroll?host=tak.example.com:8089"
        "&username=alice&token=tok"
    )
    new_p12, new_pass = tmp_path / "new.p12", tmp_path / "new.pass"
    legacy_p12, legacy_pass = tmp_path / "legacy.p12", tmp_path / "legacy.pass"
    legacy_p12.write_bytes(b"old-cert")
    legacy_pass.write_text("old-pass")
    if backfilled_sidecar:
        (tmp_path / "legacy.server").write_text("current-fingerprint")

    def fake_enroll(*args, **kwargs):
        Path(kwargs["output_path"]).write_bytes(b"new-cert")

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(new_p12), str(new_pass)),
    ), mock.patch(
        "pytak.client_functions._legacy_cert_cache_paths",
        return_value=(str(legacy_p12), str(legacy_pass)),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid",
        return_value=True,
    ), mock.patch(
        "pytak.client_functions._server_cert_fingerprint_async",
        new=AsyncMock(return_value="current-fingerprint"),
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=AsyncMock(side_effect=fake_enroll),
    ) as enroll:
        first = await resolve_tak_url(url)
        second = await resolve_tak_url(url)

    enroll.assert_called_once()
    assert first["PYTAK_TLS_CLIENT_CERT"] == str(new_p12)
    assert second["PYTAK_TLS_CLIENT_CERT"] == str(new_p12)
    assert new_p12.read_bytes() == b"new-cert"
    assert new_pass.read_text() == first["PYTAK_TLS_CERT_ENROLLMENT_PASSPHRASE"]
    assert second["PYTAK_TLS_CERT_ENROLLMENT_PASSPHRASE"] == new_pass.read_text()
    assert (tmp_path / "new.server").read_text() == "current-fingerprint"
    if os.name == "posix":
        for path in (new_p12, new_pass, tmp_path / "new.server"):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert list(tmp_path.glob(".pytak-migrate-*")) == []
    assert list(tmp_path.glob(".pytak-pass-*")) == []
    assert legacy_p12.read_bytes() == b"old-cert"
    assert legacy_pass.read_text() == "old-pass"
    assert (tmp_path / "legacy.server").exists() is backfilled_sidecar


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["silent", "raised", "partial"])
async def test_failed_legacy_migration_preserves_old_cache(tmp_path, failure):
    """No partially enrolled new-key cert may mask a working legacy entry."""
    url = (
        "tak://com.atakmap.app/enroll?host=tak.example.com:8089"
        "&username=alice&token=tok"
    )
    new_p12, new_pass = tmp_path / "new.p12", tmp_path / "new.pass"
    legacy_p12, legacy_pass = tmp_path / "legacy.p12", tmp_path / "legacy.pass"
    legacy_p12.write_bytes(b"old-cert")
    legacy_pass.write_text("old-pass")

    def fake_enroll(*args, **kwargs):
        if failure == "raised":
            raise RuntimeError("enrollment unavailable")
        if failure == "partial":
            Path(kwargs["output_path"]).write_bytes(b"invalid-cert")
        # The real enrollment class can swallow its own error and return.
        return None

    def valid_cert(path, passphrase, buffer_days=7):
        return str(path) == str(legacy_p12)

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(new_p12), str(new_pass)),
    ), mock.patch(
        "pytak.client_functions._legacy_cert_cache_paths",
        return_value=(str(legacy_p12), str(legacy_pass)),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid",
        side_effect=valid_cert,
    ), mock.patch(
        "pytak.client_functions._server_cert_fingerprint_async",
        new=AsyncMock(return_value="current-fingerprint"),
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=AsyncMock(side_effect=fake_enroll),
    ) as enroll:
        result = await resolve_tak_url(url)
        retry = await resolve_tak_url(url)

    assert result["PYTAK_TLS_CLIENT_CERT"] == str(legacy_p12)
    assert retry["PYTAK_TLS_CLIENT_CERT"] == str(legacy_p12)
    enroll.assert_called_once()
    assert result["PYTAK_TLS_CERT_ENROLLMENT_PASSPHRASE"] == "old-pass"
    assert legacy_p12.read_bytes() == b"old-cert"
    assert legacy_pass.read_text() == "old-pass"
    assert not (tmp_path / "legacy.server").exists()
    assert not new_p12.exists()
    assert not new_pass.exists()
    assert list(tmp_path.glob(".pytak-migrate-*")) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["raised", "silent"])
async def test_legacy_fingerprint_mismatch_fails_closed(tmp_path, failure):
    """A changed server fingerprint must never fall back to a stale cert."""
    url = (
        "tak://com.atakmap.app/enroll?host=tak.example.com:8089"
        "&username=alice&token=tok"
    )
    new_p12, new_pass = tmp_path / "new.p12", tmp_path / "new.pass"
    legacy_p12, legacy_pass = tmp_path / "legacy.p12", tmp_path / "legacy.pass"
    legacy_p12.write_bytes(b"old-cert")
    legacy_pass.write_text("old-pass")
    (tmp_path / "legacy.server").write_text("old-fingerprint")

    def fake_enroll(*args, **kwargs):
        if failure == "raised":
            raise RuntimeError("enrollment unavailable")

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(new_p12), str(new_pass)),
    ), mock.patch(
        "pytak.client_functions._legacy_cert_cache_paths",
        return_value=(str(legacy_p12), str(legacy_pass)),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid",
        return_value=True,
    ), mock.patch(
        "pytak.client_functions._server_cert_fingerprint_async",
        new=AsyncMock(return_value="new-fingerprint"),
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=AsyncMock(side_effect=fake_enroll),
    ) as enroll:
        with pytest.raises(RuntimeError):
            await resolve_tak_url(url)
        with pytest.raises(RuntimeError):
            await resolve_tak_url(url)

    enroll.assert_called_once()
    assert legacy_p12.read_bytes() == b"old-cert"
    assert legacy_pass.read_text() == "old-pass"
    assert (tmp_path / "legacy.server").read_text() == "old-fingerprint"
    assert not new_p12.exists()
    assert not new_pass.exists()
    assert list(tmp_path.glob(".pytak-migrate-*")) == []


@pytest.mark.asyncio
async def test_failed_legacy_migration_commit_keeps_legacy_selected(tmp_path):
    """A metadata write failure must not install a new-key p12."""
    url = (
        "tak://com.atakmap.app/enroll?host=tak.example.com:8089"
        "&username=alice&token=tok"
    )
    new_p12, new_pass = tmp_path / "new.p12", tmp_path / "new.pass"
    legacy_p12, legacy_pass = tmp_path / "legacy.p12", tmp_path / "legacy.pass"
    legacy_p12.write_bytes(b"old-cert")
    legacy_pass.write_text("old-pass")
    real_replace = os.replace

    def fake_replace(source, destination):
        if str(destination) == str(tmp_path / "new.server"):
            raise OSError("sidecar write failed")
        return real_replace(source, destination)

    def fake_enroll(*args, **kwargs):
        Path(kwargs["output_path"]).write_bytes(b"new-cert")

    def valid_cert(path, passphrase, buffer_days=7):
        return str(path) in {str(legacy_p12), str(new_p12)} or (
            str(path).endswith(".tmp") and passphrase != "old-pass"
        )

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(new_p12), str(new_pass)),
    ), mock.patch(
        "pytak.client_functions._legacy_cert_cache_paths",
        return_value=(str(legacy_p12), str(legacy_pass)),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid",
        side_effect=valid_cert,
    ), mock.patch(
        "pytak.client_functions._server_cert_fingerprint_async",
        new=AsyncMock(return_value="current-fingerprint"),
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=AsyncMock(side_effect=fake_enroll),
    ), mock.patch("pytak.client_functions.os.replace", side_effect=fake_replace):
        result = await resolve_tak_url(url)

    assert result["PYTAK_TLS_CLIENT_CERT"] == str(legacy_p12)
    assert result["PYTAK_TLS_CERT_ENROLLMENT_PASSPHRASE"] == "old-pass"
    assert legacy_p12.read_bytes() == b"old-cert"
    assert legacy_pass.read_text() == "old-pass"
    assert not new_p12.exists()
    assert not (tmp_path / "new.server").exists()
    if os.name == "posix":
        assert stat.S_IMODE(new_pass.stat().st_mode) == 0o600
    assert list(tmp_path.glob(".pytak-migrate-*")) == []
    assert list(tmp_path.glob(".pytak-pass-*")) == []


@pytest.mark.asyncio
async def test_cancelled_legacy_migration_propagates(tmp_path):
    """Cancellation must not be converted into a legacy-cache success."""
    url = (
        "tak://com.atakmap.app/enroll?host=tak.example.com:8089"
        "&username=alice&token=tok"
    )
    new_p12, new_pass = tmp_path / "new.p12", tmp_path / "new.pass"
    legacy_p12, legacy_pass = tmp_path / "legacy.p12", tmp_path / "legacy.pass"
    legacy_p12.write_bytes(b"old-cert")
    legacy_pass.write_text("old-pass")

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(new_p12), str(new_pass)),
    ), mock.patch(
        "pytak.client_functions._legacy_cert_cache_paths",
        return_value=(str(legacy_p12), str(legacy_pass)),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid",
        return_value=True,
    ), mock.patch(
        "pytak.client_functions._server_cert_fingerprint_async",
        new=AsyncMock(return_value="current-fingerprint"),
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=AsyncMock(side_effect=asyncio.CancelledError),
    ):
        with pytest.raises(asyncio.CancelledError):
            await resolve_tak_url(url)

    assert legacy_p12.read_bytes() == b"old-cert"
    assert not new_p12.exists()
    assert not new_pass.exists()
    assert list(tmp_path.glob(".pytak-migrate-*")) == []


@pytest.mark.asyncio
async def test_resolve_tak_url_no_legacy_fallback_when_not_present(tmp_path):
    """resolve_tak_url enrolls fresh when neither new nor legacy cert exist."""
    url = "tak://com.atakmap.app/enroll?host=tak.example.com:8089&username=alice&token=tok"

    new_p12 = str(tmp_path / "new.p12")
    new_pass = str(tmp_path / "new.pass")
    legacy_p12 = str(tmp_path / "legacy.p12")  # does not exist
    legacy_pass = str(tmp_path / "legacy.pass")

    def fake_enroll(*a, **kw):
        Path(kw["output_path"]).write_bytes(b"freshcertdata")
        return None

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(new_p12, new_pass),
    ), mock.patch(
        "pytak.client_functions._legacy_cert_cache_paths",
        return_value=(legacy_p12, legacy_pass),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid", return_value=True
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=AsyncMock(side_effect=fake_enroll),
    ):
        result = await resolve_tak_url(url)

    # Should enroll and return the new-key cert path
    assert result["PYTAK_TLS_CLIENT_CERT"] == new_p12


@pytest.mark.asyncio
async def test_resolve_tak_url_reenrolls_when_server_fingerprint_changes(tmp_path):
    """A valid cached p12 is stale if the TAK server cert changed."""
    url = "tak://com.atakmap.app/enroll?host=tak.example.com:8089&username=alice&token=tok"

    new_p12 = tmp_path / "new.p12"
    new_pass = tmp_path / "new.pass"
    server_fp = tmp_path / "new.server"
    new_p12.write_bytes(b"oldcertdata")
    new_pass.write_text("stored_passphrase")
    server_fp.write_text("old-server-fingerprint")

    def fake_enroll(*a, **kw):
        Path(kw["output_path"]).write_bytes(b"freshcertdata")
        return None

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(new_p12), str(new_pass)),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid", return_value=True
    ), mock.patch(
        "pytak.client_functions._server_cert_fingerprint_async",
        new=AsyncMock(return_value="new-server-fingerprint"),
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment",
        new=AsyncMock(side_effect=fake_enroll),
    ) as mock_enroll:
        result = await resolve_tak_url(url)
        mock_enroll.assert_called_once()

    assert result["PYTAK_TLS_CLIENT_CERT"] == str(new_p12)
    assert new_p12.read_bytes() == b"freshcertdata"
    assert server_fp.read_text() == "new-server-fingerprint"


@pytest.mark.asyncio
async def test_resolve_tak_url_uses_cached_cert_when_server_fingerprint_same(tmp_path):
    """A matching server fingerprint keeps the valid cached p12."""
    url = "tak://com.atakmap.app/enroll?host=tak.example.com:8089&username=alice&token=tok"

    new_p12 = tmp_path / "new.p12"
    new_pass = tmp_path / "new.pass"
    server_fp = tmp_path / "new.server"
    new_p12.write_bytes(b"oldcertdata")
    new_pass.write_text("stored_passphrase")
    server_fp.write_text("same-server-fingerprint")

    with mock.patch(
        "pytak.client_functions._cert_cache_paths",
        return_value=(str(new_p12), str(new_pass)),
    ), mock.patch(
        "pytak.client_functions._cached_cert_valid", return_value=True
    ), mock.patch(
        "pytak.client_functions._server_cert_fingerprint_async",
        new=AsyncMock(return_value="same-server-fingerprint"),
    ), mock.patch(
        "pytak.crypto_classes.CertificateEnrollment.begin_enrollment"
    ) as mock_enroll:
        result = await resolve_tak_url(url)
        mock_enroll.assert_not_called()

    assert result["PYTAK_TLS_CLIENT_CERT"] == str(new_p12)
    assert server_fp.read_text() == "same-server-fingerprint"
