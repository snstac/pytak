"""Offline checks at the XML trust boundaries, including the size of reads."""

import asyncio
import zipfile
from unittest import mock
from xml.etree import ElementTree as ET

import pytest

import pytak
from pytak import _xml, classes
from pytak.cli_main import _pretty_xml
from pytak.crypto_classes import CertificateEnrollment
from pytak.functions import load_preferences


@pytest.mark.parametrize(
    "data",
    [
        b"<!DOCTYPE x><x><entry name='O' value='bad'/></x>",
        b'<!DOCTYPE x [<!ENTITY e "bad">]><x>&e;</x>',
        b'<!DOCTYPE x SYSTEM "file:///unused"><x/>',
        b'<?xml version="1.0" encoding="unknown-charset"?><x/>',
        b"<x>",
        b"<x>" * 65 + b"</x>" * 65,
        b"<x>" + b"<e/>" * _xml.MAX_ELEMENTS + b"</x>",
        b"<x>" + b" " * _xml.MAX_XML_BYTES + b"</x>",
    ],
    ids=["dtd", "entity", "external", "encoding", "broken", "depth", "count", "size"],
)
def test_rejected_documents(data, tmp_path):
    path = tmp_path / "test.pref"
    path.write_bytes(data)
    with pytest.raises(ValueError, match="preferences XML"):
        load_preferences(str(path), str(tmp_path))
    assert CertificateEnrollment()._parse_config_xml(data) == {}
    assert _pretty_xml(data) is data


def test_preference_read_is_bounded():
    stream = mock.mock_open(read_data=b"<preferences/>")
    with mock.patch("builtins.open", stream):
        load_preferences("input.pref", ".")
    stream().read.assert_called_once_with(_xml.MAX_XML_BYTES + 1)


@pytest.mark.parametrize(
    "value, field",
    [
        ("", "connectString0"),
        ("incomplete", "connectString0"),
        ("host:invalid:ssl", "port"),
        ("host:8089:ssl", "certificateLocation"),
    ],
)
def test_incomplete_preference_package(tmp_path, value, field, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    package = tmp_path / "bad.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr(
            "config.pref",
            f"<preferences><entry key='connectString0'>{value}</entry></preferences>",
        )
    with pytest.raises(ValueError, match=field):
        pytak.read_pref_package(str(package))


def test_utf8_byte_limit_is_inclusive(monkeypatch):
    monkeypatch.setattr(_xml, "MAX_XML_BYTES", 9)
    assert _xml.parse_xml("<x>é</x>").text == "é"
    with pytest.raises(ValueError, match="byte limit"):
        _xml.parse_xml("<x>éa</x>")


@pytest.mark.asyncio
async def test_stream_limit_includes_terminator(monkeypatch):
    reader = asyncio.StreamReader()
    reader.feed_data(b"<event></event>")
    monkeypatch.setattr(classes, "_MAX_COT_EVENT_SIZE", 14)
    with pytest.raises(classes._CoTEventTooLargeError):
        await pytak.RXWorker(asyncio.Queue(), {}, reader).readcot()


@pytest.mark.asyncio
async def test_server_config_stops_at_first_oversized_chunk():
    class Response:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        @property
        def content(self):
            return self

        async def iter_chunked(self, size):
            for _ in range(_xml.MAX_XML_BYTES // size + 1):
                yield b" " * size
            pytest.fail("read beyond the first oversized chunk")

    session = mock.Mock()
    session.get.return_value = Response()
    enrollment = CertificateEnrollment()
    with mock.patch.object(enrollment, "_parse_config_xml") as parse:
        assert (
            await enrollment._generate_csr("u", "p", session, "example.org", None)
            is None
        )
    parse.assert_not_called()


def test_fragment_disallows_partial_tree():
    with pytest.raises(ET.ParseError):
        _xml.parse_xml("<a/></detail><b/>", fragment=True)
