"""Enrollment identity, migration and failed-refresh regression tests (#101)."""

import hashlib
import os
from pathlib import Path
from unittest import mock

import pytest

from pytak import client_functions as cf
from pytak.cli_main import _clear_tak_cert_cache
from pytak.crypto_classes import CertificateEnrollment

URL = "tak://com.atakmap.app/enroll?host={}&username=alice&token=dummy"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)


def test_identity_is_unambiguous_and_normalizes_hosts():
    paths = cf._cert_cache_paths
    assert paths("2001:db8::1", 8089, "u") == paths("[2001:db8:0::1]", 8443, "u")
    assert paths("host", 1, "a:b") != paths("host:a", 1, "b")
    assert paths("host", 1, "alice") != paths("host", 1, "Alice")
    assert paths("host", 1, "u") != paths("other", 1, "u")


@pytest.mark.asyncio
async def test_switching_transport_reuses_identity(monkeypatch):
    probes, enrollments = [], []

    async def probe(host, port):
        probes.append((host, port))
        return "enrollment-cert"

    async def enroll(self, **kwargs):
        enrollments.append(kwargs["domain"])
        staging = Path(kwargs["output_path"])
        if os.name == "posix":
            assert staging.stat().st_mode & 0o777 == 0o600
        staging.write_bytes(b"new")

    monkeypatch.setattr(cf, "_server_cert_fingerprint_async", probe)
    monkeypatch.setattr(CertificateEnrollment, "begin_enrollment", enroll)
    monkeypatch.setattr(cf, "_cached_cert_valid", lambda *a, **kw: True)
    first = await cf.resolve_tak_url(URL.format("tak.test:8089"))
    second = await cf.resolve_tak_url(URL.format("tak.test:8443"))
    assert first["COT_URL"] == "tls://tak.test:8089"
    assert second["COT_URL"] == "wss://tak.test:8443/takproto/1"
    assert first["PYTAK_TLS_CLIENT_CERT"] == second["PYTAK_TLS_CLIENT_CERT"]
    assert probes == [("tak.test", 8446)] * 2
    assert enrollments == ["tak.test"]


def _seed(cert, fingerprint):
    cert.write_bytes(b"original")
    cert.with_suffix(".pass").write_text("original-pass")
    cert.with_suffix(".server").write_text(fingerprint)


@pytest.mark.asyncio
@pytest.mark.parametrize("fingerprint", [None, "matching"])
async def test_existing_port_key_works_across_ports(fingerprint, tmp_path, monkeypatch):
    cache = tmp_path / ".pytak" / "certs"
    cache.mkdir(parents=True)
    key = hashlib.sha256(b"tak.test:8089:alice").hexdigest()[:32]
    old = cache / (key + ".p12")
    _seed(old, "matching")

    async def probe(*args):
        return fingerprint

    monkeypatch.setattr(cf, "_server_cert_fingerprint_async", probe)
    monkeypatch.setattr(cf, "_cached_cert_valid", lambda *a: True)
    with mock.patch.object(CertificateEnrollment, "begin_enrollment") as enroll:
        result = await cf.resolve_tak_url(URL.format("tak.test:8443"))
        enroll.assert_not_called()
    assert result["PYTAK_TLS_CLIENT_CERT"] == str(old)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["silent", "invalid", "replace"])
async def test_failed_refresh_does_not_relabel_old_certificate(failure, monkeypatch):
    cert = Path(cf._cert_cache_paths("tak.test", 8089, "alice")[0])
    _seed(cert, "old")
    replace = os.replace

    def publish(src, dest):
        if Path(dest) == cert:
            raise OSError("cannot publish")
        replace(src, dest)

    async def probe(*args):
        return "new"

    async def enroll(self, **kwargs):
        if failure != "silent":
            Path(kwargs["output_path"]).write_bytes(b"staged")

    def valid(path, *args, **kwargs):
        return Path(path) == cert or failure == "replace"

    monkeypatch.setattr(cf, "_server_cert_fingerprint_async", probe)
    monkeypatch.setattr(cf, "_cached_cert_valid", valid)
    monkeypatch.setattr(CertificateEnrollment, "begin_enrollment", enroll)
    monkeypatch.setattr(os, "replace", publish)
    with pytest.raises((RuntimeError, OSError)):
        await cf.resolve_tak_url(URL.format("tak.test:8089"))
    assert cert.read_bytes() == b"original"
    assert cert.with_suffix(".pass").read_text() == "original-pass"
    assert cert.with_suffix(".server").read_text() == "old"
    assert not list(cert.parent.glob(".pytak-*"))


def test_rejection_clears_all_formats_only_for_this_user():
    args = ("tak.test", 8089, "alice")
    current = Path(cf._cert_cache_paths(*args)[0])
    other = Path(cf._cert_cache_paths("tak.test", 8089, "bob")[0])
    _seed(current, "stale")
    _seed(other, "keep")
    for path, _ in cf._previous_cache_paths(*args):
        _seed(Path(path), "stale")
    _clear_tak_cert_cache(URL.format("tak.test:8089"))
    assert set(current.parent.iterdir()) == {
        other,
        other.with_suffix(".pass"),
        other.with_suffix(".server"),
    }
