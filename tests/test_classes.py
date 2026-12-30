#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Copyright Sensors & Signals LLC https://www.snstac.com/
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

"""Python Team Awareness Kit (PyTAK) Module Tests.

Some methods borrowed from https://github.com/aio-libs/aiohttp"""

import asyncio
import enum
import inspect

from configparser import ConfigParser
from typing import Any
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
from pytak import classes as pytak_classes


_SENTINEL = enum.Enum("_SENTINEL", "sentinel")
sentinel = _SENTINEL.sentinel


def make_mocked_coro(
    return_value: Any = sentinel, raise_exception: Any = sentinel
) -> Any:
    """Creates a coroutine mock."""

    async def mock_coro(*args: Any, **kwargs: Any) -> Any:
        if raise_exception is not sentinel:
            raise raise_exception
        if not inspect.isawaitable(return_value):
            return return_value
        await return_value

    return mock.Mock(wraps=mock_coro)


@pytest.fixture
def transport(buf):
    transport = mock.Mock()

    def write(chunk):
        buf.extend(chunk)

    transport.write.side_effect = write
    transport.is_closing.return_value = False
    return transport


@pytest.fixture
def protocol(loop, transport):
    protocol = mock.Mock(transport=transport)
    protocol._drain_helper = make_mocked_coro()
    return protocol


@pytest.mark.asyncio
async def test_worker():
    event_queue: asyncio.Queue = asyncio.Queue()
    await event_queue.put("taco1")
    await event_queue.put("taco2")
    await event_queue.put("taco3")
    worker: pytak.Worker = pytak.Worker(event_queue)
    worker.handle_data = lambda data: event_queue.put(data)
    await worker.run_once()
    event = await event_queue.get()
    assert "taco2" == event


@pytest.mark.asyncio
async def test_eventworker() -> None:
    """Test EventWorker."""
    event_queue: asyncio.Queue = asyncio.Queue()
    await event_queue.put(b"taco1")
    await event_queue.put(b"taco2")

    transport = mock.Mock()
    transport.write = mock.Mock()
    transport.is_closing = mock.Mock()

    protocol = mock.Mock()
    protocol._drain_helper = AsyncMock()

    mock_reader = mock.Mock(spec=asyncio.StreamReader)
    mock_writer = mock.Mock(spec=asyncio.StreamWriter)
    mock_writer.transport = transport
    mock_writer.write = transport.write
    mock_writer.drain = AsyncMock()

    with mock.patch(
        "asyncio.open_connection",
        new=AsyncMock(return_value=(mock_reader, mock_writer)),
    ):
        _, writer = await asyncio.open_connection()
        worker: pytak.Worker = pytak.TXWorker(event_queue, {}, writer)

        await worker.run_once()

        remaining_event = await event_queue.get()
        assert b"taco2" == remaining_event

        popped = transport.write.mock_calls.pop()
        # Python 3.7: popped[1][0]
        # Python 3.8+: popped.args[0]
        assert b"taco1" == popped[1][0]


def test_simple_cot_event_to_xml() -> None:
    """Test SimpleCOTEvent to XML."""
    event = pytak.SimpleCOTEvent(
        lat=37.7749, lon=-122.4194, uid="user1", stale=60, cot_type="a-f-G-U-C"
    )
    xml = event.to_xml()
    assert xml.tag == "event"
    assert xml.attrib["version"] == "2.0"
    assert xml.attrib["uid"] == "user1"
    assert xml.attrib["type"] == "a-f-G-U-C"

    point = xml.find("point")
    assert point is not None
    assert point.attrib["lat"] == "37.7749"
    assert point.attrib["lon"] == "-122.4194"


def test_cot_event_to_xml():
    """Test COTEvent to XML."""
    event = pytak.COTEvent(
        lat=37.7749,
        lon=-122.4194,
        uid="user1",
        stale=60,
        cot_type="a-f-G-U-C",
        le=100,
        ce=200,
        hae=300,
    )
    xml = event.to_xml()
    assert xml.tag == "event"
    assert xml.attrib["version"] == "2.0"
    assert xml.attrib["uid"] == "user1"
    assert xml.attrib["type"] == "a-f-G-U-C"

    point = xml.find("point")
    assert point is not None
    assert point.attrib["lat"] == "37.7749"
    assert point.attrib["lon"] == "-122.4194"
    assert point.attrib["le"] == "100"
    assert point.attrib["ce"] == "200"
    assert point.attrib["hae"] == "300"


def test_simple_cot_event_as_obj():
    """Test SimpleCOTEvent as object."""
    event = pytak.SimpleCOTEvent(
        lat=37.7749, lon=-122.4194, uid="user1", stale=60, cot_type="a-f-G-U-C"
    )
    assert event.lat == 37.7749
    assert event.lon == -122.4194
    assert event.uid == "user1"
    assert event.stale == 60
    assert event.cot_type == "a-f-G-U-C"


def test_simple_cot_as_str():
    """Test SimpleCOTEvent as str."""
    event = pytak.SimpleCOTEvent(
        lat=37.7749, lon=-122.4194, uid="user1", stale=60, cot_type="a-f-G-U-C"
    )
    event = str(event)
    assert "37.7749" in event
    assert "-122.4194" in event
    assert "user1" in event
    assert "a-f-G-U-C" in event


def test_cot_event_as_obj():
    """Test COTEvent as object."""
    event = pytak.COTEvent(
        lat=37.7749,
        lon=-122.4194,
        uid="user1",
        stale=60,
        cot_type="a-f-G-U-C",
        le=100,
        ce=200,
        hae=300,
    )
    assert event.lat == 37.7749
    assert event.lon == -122.4194
    assert event.uid == "user1"
    assert event.stale == 60
    assert event.cot_type == "a-f-G-U-C"
    assert event.le == 100
    assert event.ce == 200
    assert event.hae == 300


def test_cot_event_as_str():
    """Test COTEvent as str."""
    event = pytak.COTEvent(
        lat=37.7749,
        lon=-122.4194,
        uid="user1",
        stale=60,
        cot_type="a-f-G-U-C",
        le=100,
        ce=200,
        hae=300,
    )
    print(event)
    event = str(event)
    assert "37.7749" in event
    assert "-122.4194" in event
    assert "user1" in event
    assert "a-f-G-U-C" in event
    assert "100" in event
    assert "200" in event
    assert "300" in event


@pytest.fixture
def config():
    config = ConfigParser()
    config.add_section("pytak")
    config.set("pytak", "COT_URL", "tcp://example.com:8087")
    config.set("pytak", "COT_HOST_ID", "user1")
    config = config["pytak"]
    return config


@pytest.fixture
def tx_queue():
    return asyncio.Queue()


@pytest.fixture
def rx_queue():
    return asyncio.Queue()


@pytest.fixture
def cli_tool(config, tx_queue, rx_queue):
    return pytak.CLITool(config, tx_queue, rx_queue)


def test_clitool_init(config, tx_queue, rx_queue):
    cli_tool = pytak.CLITool(config, tx_queue, rx_queue)
    assert cli_tool.config == config
    assert cli_tool.tx_queue == tx_queue
    assert cli_tool.rx_queue == rx_queue


@pytest.mark.asyncio
async def test_clitool_hello_event(cli_tool, tx_queue):
    await cli_tool.hello_event()
    assert tx_queue.qsize() == 1


@pytest.mark.asyncio
async def test_clitool_run_propagates_worker_exception(cli_tool):
    class _FailingWorker:
        async def run(self):
            raise RuntimeError("boom")

        async def close(self):
            return

    cli_tool.add_task(_FailingWorker())

    with pytest.raises(RuntimeError, match="boom"):
        await cli_tool.run()


@pytest.mark.asyncio
async def test_clitool_run_closes_workers_on_exception(cli_tool):
    class _FailingWorker:
        def __init__(self):
            self.closed = False

        async def run(self):
            raise RuntimeError("boom")

        async def close(self):
            self.closed = True

    class _BlockingWorker:
        def __init__(self):
            self.closed = False

        async def run(self):
            while True:
                await asyncio.sleep(1)

        async def close(self):
            self.closed = True

    failing = _FailingWorker()
    blocking = _BlockingWorker()
    cli_tool.add_task(failing)
    cli_tool.add_task(blocking)

    with pytest.raises(RuntimeError, match="boom"):
        await cli_tool.run()

    assert failing.closed is True
    assert blocking.closed is True


@pytest.mark.asyncio
async def test_clitool_closes_worker_before_waiting_for_cancellation(cli_tool):
    """A close hook must be able to unblock a cancellation-resistant worker."""

    class _FailingWorker:
        async def run(self):
            raise ConnectionAbortedError("WebSocket closed by server")

        async def close(self):
            return

    class _CloseUnblocksWorker:
        def __init__(self):
            self.release = asyncio.Event()
            self.closed = False

        async def run(self):
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                # Model a listener whose run coroutine cannot finish until its
                # close hook shuts down an owned socket/client task.
                await self.release.wait()

        async def close(self):
            self.closed = True
            self.release.set()

    blocked = _CloseUnblocksWorker()
    cli_tool.add_task(_FailingWorker())
    cli_tool.add_task(blocked)

    with pytest.raises(ConnectionAbortedError, match="closed by server"):
        await asyncio.wait_for(cli_tool.run(), timeout=1.0)

    assert blocked.closed is True


@pytest.mark.asyncio
async def test_clitool_cleanup_timeout_preserves_worker_exception(
    cli_tool, monkeypatch
):
    """A stuck close hook must not hide the transport exception."""
    monkeypatch.setattr(pytak_classes, "_WORKER_SHUTDOWN_TIMEOUT", 0.01)

    class _FailingWorker:
        async def run(self):
            raise ConnectionAbortedError("WebSocket closed by server")

        async def close(self):
            return

    class _SlowCloseWorker:
        async def run(self):
            while True:
                await asyncio.sleep(1)

        async def close(self):
            await asyncio.sleep(3600)

    cli_tool.add_task(_FailingWorker())
    cli_tool.add_task(_SlowCloseWorker())

    with pytest.raises(ConnectionAbortedError, match="closed by server"):
        await asyncio.wait_for(cli_tool.run(), timeout=1.0)
