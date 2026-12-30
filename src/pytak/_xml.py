"""Bound the XML PyTAK parses, independently of transport framing limits."""

from typing import Union
from xml.etree import ElementTree as ET

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import DefusedXMLParser

MAX_XML_BYTES = 1024 * 1024
MAX_DEPTH = 64
MAX_ELEMENTS = 32768


class _BoundedTreeBuilder(ET.TreeBuilder):
    """Stop while building, before deeply nested trees reach serialization."""

    depth = 0
    elements = 0

    def start(self, tag, attrs):
        self.depth += 1
        self.elements += 1
        if self.depth > MAX_DEPTH or self.elements > MAX_ELEMENTS:
            raise ValueError("XML structure exceeds limit")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def parse_xml(data: Union[str, bytes], *, fragment: bool = False) -> ET.Element:
    """Parse a document or sibling detail nodes; never return a partial tree."""
    if len(data) > MAX_XML_BYTES or (
        isinstance(data, str) and len(data.encode("utf-8")) > MAX_XML_BYTES
    ):
        raise ValueError("XML byte limit exceeded")
    parser = DefusedXMLParser(
        target=_BoundedTreeBuilder(),
        forbid_dtd=True,
        forbid_entities=True,
        forbid_external=True,
    )
    try:
        # Protobuf detail can contain multiple siblings. Feed the fixed root
        # separately and require a complete, balanced document before grafting.
        if fragment:
            parser.feed("<detail>")
        parser.feed(data)
        if fragment:
            parser.feed("</detail>")
        return parser.close()
    except (DefusedXmlException, LookupError) as exc:
        raise ValueError("Forbidden XML declaration or encoding") from exc
