"""CLITool accepts both full parsers and the flat configs gateways pass."""

import asyncio
from configparser import ConfigParser

import pytest

import pytak


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["parser", "proxy", "dict"])
async def test_config_through_setup_and_hello(kind):
    options = {
        "COT_URL": "log://stdout",
        "COT_HOST_ID": "offline-cot",
        "MAX_IN_QUEUE": "3",
        "MAX_OUT_QUEUE": "7",
    }
    parser = ConfigParser()
    parser["other"] = {"MAX_IN_QUEUE": "1"}
    parser["pytak"] = options
    config = {"parser": parser, "proxy": parser["pytak"], "dict": options}[kind]
    tool = pytak.CLITool(config)
    assert tool.config is (parser["pytak"] if kind == "parser" else config)
    assert (tool.rx_queue.maxsize, tool.tx_queue.maxsize) == (3, 7)
    await tool.setup()
    assert any(isinstance(task, pytak.TXWorker) for task in tool.tasks)
    await tool.hello_event()
    assert b'uid="offline-cot"' in tool.tx_queue.get_nowait()


@pytest.mark.asyncio
async def test_sole_gateway_section_inherits_defaults_and_stays_live():
    parser = ConfigParser(defaults={"capacity": "4"})
    parser["spotcot"] = {"MAX_OUT_QUEUE": "%(capacity)s"}
    tx, rx = asyncio.Queue(), asyncio.Queue()
    tool = pytak.CLITool(parser, tx, rx)
    assert tool.tx_queue is tx and tool.rx_queue is rx
    assert tool.max_out_queue == 4
    parser["spotcot"]["COT_HOST_ID"] = "updated"
    assert tool.config.get("COT_HOST_ID") == "updated"


def test_parser_without_sections_and_reassignment():
    tool = pytak.CLITool(ConfigParser(defaults={"MAX_IN_QUEUE": "9"}))
    assert tool.max_in_queue == 9
    tool.config = ConfigParser()
    assert tool.config.get("COT_URL") is None


def test_ambiguous_parser_requires_explicit_section():
    parser = ConfigParser()
    parser["first"] = {}
    parser["second"] = {}
    with pytest.raises(ValueError, match="first, second"):
        pytak.CLITool(parser)
    assert pytak.CLITool(parser["second"]).config is parser["second"]
