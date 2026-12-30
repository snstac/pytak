"""Async certificate enrollment never needs a live test server."""

from unittest import mock

import pytest

from pytak.crypto_classes import CertificateEnrollment


@pytest.mark.asyncio
async def test_async_enrollment():
    enrollment = CertificateEnrollment()
    with mock.patch("aiohttp.ClientSession.get", side_effect=OSError("offline")) as get, mock.patch(
        "aiohttp.ClientSession.post"
    ) as post:
        await enrollment.begin_enrollment(
            domain="example.invalid", username="test", password="test", trust_all=True
        )
    get.assert_called_once()
    post.assert_not_called()


@pytest.mark.asyncio
async def test_session_creation():
    async with CertificateEnrollment()._create_session(trust_all=True) as session:
        assert not session.closed
    assert session.closed
