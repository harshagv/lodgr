"""What the XML parser gets, and what comes back (app/xml_files.py, ISS-0118).

The rules are in tests/m2_support.py item 4, "What Tally really writes"; what becomes of whole exports is in
tests/scenarios/in/test_tally_exports_in.py. These cover what an export does not reach: the limits of what XML has, every
place and encoding, what must stay as it is, and what a hostile file costs.
"""

from __future__ import annotations

import codecs
import gc
import time
import tracemalloc

import pytest

import app.xml_files as xml_files
from app.xml_files import read_xml

FFFD = "\ufffd"


def _named(encoding: str, text: str) -> str:
    return f'<?xml version="1.0" encoding="{encoding}"?>{text}'


# -- which characters ------------------------------------------------------------------------------

# At and beside each limit of production [2] of XML 1.0 (https://www.w3.org/TR/xml/#charsets).
XML_HAS = (0x9, 0xA, 0xD, 0x20, 0x26, 0x3C, 0x7F, 0x85, 0xD7FF, 0xE000, 0xFFFD, 0x10000, 0x1FFFE, 0x10FFFF)
XML_HAS_NOT = (0, 1, 4, 8, 0xB, 0xC, 0xE, 0x1F, 0xD800, 0xDFFF, 0xFFFE, 0xFFFF, 0x110000, 10**7, 2**32 + 65)


@pytest.mark.parametrize("number", XML_HAS + XML_HAS_NOT, ids=hex)
def test_only_references_to_what_xml_does_not_have_are_replaced(number: int) -> None:
    means = chr(number) if number in XML_HAS else FFFD
    zeros = "0" * 5000  # int() refuses a text of so many digits
    for written in (
        f"{number}",
        f"000{number}",
        f"{zeros}{number}",
        f"x{number:x}",
        f"x{number:X}",
        f"x{zeros}{number:x}",
    ):
        root = read_xml(f"<a b='&#{written};'>&#{written};&#4;</a>".encode())
        assert root is not None and (root.get("b"), root.text) == (means, means + FFFD), written[-20:]


def test_a_number_of_any_length_is_one_character() -> None:
    root = read_xml(f"<a>1&#{'9' * 5000};2&#x{'F' * 5000};3</a>".encode())
    assert root is not None and root.text == f"1{FFFD}2{FFFD}3"


# -- where, and in which encoding ------------------------------------------------------------------

# The first line's name for the encoding ("" is no such line), the encoding, the mark in front, and letters that it has.
ENCODINGS = [
    ("", "utf-8", b"", "é₹😀"),
    ("", "utf-8", codecs.BOM_UTF8, "é₹😀"),
    ("UTF-8", "utf-8", b"", "é₹😀"),
    ("", "utf-16-le", b"", "é₹😀"),
    ("", "utf-16-be", b"", "é₹😀"),
    ("UTF-16", "utf-16-le", codecs.BOM_UTF16_LE, "é₹😀"),
    ("UTF-16", "utf-16-be", codecs.BOM_UTF16_BE, "é₹😀"),
    ("windows-1252", "windows-1252", b"", "é€"),
    ("windows-1252", "windows-1252", codecs.BOM_UTF8, "é€"),
    ("ISO-8859-1", "latin-1", b"", "é\x85"),
    ("US-ASCII", "ascii", b"", "e"),
]


@pytest.mark.parametrize(("name", "codec", "mark", "letters"), ENCODINGS)
def test_they_are_replaced_wherever_they_stand_in_every_encoding(
    name: str, codec: str, mark: bytes, letters: str
) -> None:
    unicode = codec.startswith("utf")
    bad = "".join(map(chr, XML_HAS_NOT[:8])) + ("\ufffe\uffff" if unicode else "")
    text = f"<a b='{letters}{bad}'><!--{bad}&#4;--><?p {bad}&#4;?>{bad}{letters}<![CDATA[{bad}{letters}]]>&#4;<c/>{bad}</a>"
    root = read_xml(mark + (_named(name, text) if name else text).encode(codec))
    gone = FFFD * len(bad)
    assert root is not None
    assert (root.get("b"), root.text, root[0].tail) == (
        letters + gone,
        f"{gone}{letters}{gone}{letters}{FFFD}",
        gone,
    )


@pytest.mark.parametrize(
    ("inside", "text"),
    [
        ("<![CDATA[&#4;]]>&#4;", f"&#4;{FFFD}"),
        ("<![CDATA[]]]]>&#4;", f"]]{FFFD}"),
        ("<![CDATA[<!--]]>&#4;<![CDATA[-->]]>", f"<!--{FFFD}-->"),
        ("<![CDATA[<?p ]]>&#4;", f"<?p {FFFD}"),
        ("<!--<![CDATA[-->&#4;<!--]]>-->", FFFD),
        ("<!--<?p -->&#4;<?p ?>", FFFD),
        ("<?p <!--?>&#4;<!---->", FFFD),
        ("<?p <![CDATA[?>&#4;", FFFD),
        ("]\x04]>", f"]{FFFD}]>"),  # the end of no section comes into being
    ],
)
def test_a_reference_is_only_text_in_a_section_a_comment_or_an_instruction(inside: str, text: str) -> None:
    for codec in ("utf-8", "utf-16"):
        root = read_xml(f"<a>{inside}</a>".encode(codec))
        assert root is not None and root.text == text


def test_bytes_that_are_letters_in_their_encoding_stay_letters() -> None:
    """The three bytes of ``ï¿¾`` in windows-1252 are those of U+FFFE in UTF-8."""
    root = read_xml(_named("windows-1252", "<a>&#4;ï¿¾</a>").encode("windows-1252"))
    assert root is not None and root.text == f"{FFFD}ï¿¾"


# -- what stays as it is ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "text"),
    [
        (f"<a>&amp;&#8377;&#10;{FFFD}<![CDATA[&#4;]]><!--&#4;--></a>".encode(), f"&₹\n{FFFD}&#4;"),
        (_named("windows-1252", "<a>ï¿¾</a>").encode("windows-1252"), "ï¿¾"),
        (b"<a>", None),
        (b"", None),
        (b"Date,Narration\n01/07/2026,&#4;\n", None),
        (b'{"a": "&#4;"}', None),
        (b'\xef\xbb\xbf{"a": "&#4;"}', None),
        ('{"a": "&#4;"}'.encode("utf-16"), None),
    ],
)
def test_a_file_that_is_read_or_is_no_xml_is_not_touched(
    raw: bytes, text: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(xml_files, "_replaced", lambda *_: pytest.fail("it was"))
    root = read_xml(raw)
    assert (None if root is None else root.text) == text


FAULTS = {
    "cut off": "<a>&#4;",
    "a tag that is not closed": "<a>&#4;<b></a>",
    "a bare ampersand": "<a>&#4; & b</a>",
    "a reference without its end": "<a>&#4;&#4</a>",
    "a reference without a number": "<a>&#4;&#;</a>",
    "a reference with a capital X": "<a>&#4;&#X4;</a>",
    "a reference with a space": "<a>&#4;&# 4;</a>",
    "a reference that would come into being": "<a>&#&#4;65;</a>",
    "a reference with one in it": "<a>&#\x0465;</a>",
    "a name of a reference with one in it": "<a>&a\x04mp;</a>",
    "an entity that nobody declared": "<a>&#4;&nbsp;</a>",
    "one in the name of a tag": "<a><b\x04/></a>",
    "a reference in the name of a tag": "<a><b&#4;/></a>",
    "one before an attribute": "<a \x04 b='c'/>",
    "one in the start of a comment": "<a><!\x04-- b --></a>",
    "one before the root": "&#4;<a/>",
    "one behind the root": "<a/>\x04",
    "a DTD": "<!--\x04--><!DOCTYPE a><a/>",
    "an entity of a DTD": "<!--\x04--><!DOCTYPE a [<!ENTITY b 'c'>]><a>&b;</a>",
}


@pytest.mark.parametrize("fault", FAULTS)
def test_nothing_else_is_repaired(fault: str) -> None:
    assert [read_xml(FAULTS[fault].encode(codec)) for codec in ("utf-8", "utf-16")] == [None, None]


@pytest.mark.parametrize(
    ("name", "codec", "text"),
    [
        ("UTF-8", "latin-1", "é"),
        ("US-ASCII", "latin-1", "é"),
        ("windows-1252", "latin-1", "\x81"),
        ("UTF8", "utf-8", "é"),  # under this name the parser takes each byte for a character
        ("iso2022_jp", "iso2022_jp", "日"),  # and under this one
        ("windows-1252", "utf-16", ""),
        ("UTF-16", "utf-8", ""),
    ],
)
def test_a_file_in_another_encoding_than_it_says_is_not_read_for_having_one(
    name: str, codec: str, text: str
) -> None:
    for character in ("", "&#4;"):
        assert read_xml(_named(name, f"<a>{character}{text}</a>").encode(codec)) is None


def test_a_file_in_utf16_with_half_a_character_is_refused() -> None:
    assert read_xml("<a>&#4;</a>".encode("utf-16") + b"\0") is None
    assert read_xml("<a>&#4;\ud83d</a>".encode("utf-16", "surrogatepass")) is None


# -- encodings that cannot be used -----------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["x-tally", "hex", "rot13", "idna", "undefined", "cp037", "shift_jis", "utf-32"]
)
def test_an_encoding_that_cannot_be_used_makes_a_file_unreadable(name: str) -> None:
    assert [read_xml(_named(name, f"<a>{text}</a>").encode()) for text in ("b", "&#4;")] == [None, None]


def test_a_name_too_long_for_an_encoding_is_not_looked_up() -> None:
    """Python would keep it for as long as the process runs, so a few uploads could fill a worker's memory."""
    asked: list[str] = []
    look_up = asked.append
    codecs.register(look_up)
    try:
        assert read_xml(_named("x" * 10_000, "<a/>").encode()) is None
        assert asked == []
    finally:
        codecs.unregister(look_up)


# -- what a hostile file costs ---------------------------------------------------------------------


def _full_of(part: str, characters: int, codec: str) -> bytes:
    """A file of this size with ``part`` over and over, behind one character that makes Lodgr go through all of it."""
    return _named(codec, "<a>&#4;" + part * (characters // len(part)) + "</a>").encode(codec)


def _peak(raw: bytes) -> int:
    """The most memory that reading ``raw`` took, beside the file itself."""
    tracemalloc.start()
    try:
        read_xml(raw)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("part", ["&#4;", "&#", "&#0", "<!--", "<![CDATA[", "<?", "<!---->", "]]"])
@pytest.mark.parametrize("codec", ["utf-8", "utf-16", "windows-1252"])
def test_time_grows_only_with_the_file(part: str, codec: str) -> None:
    """This takes milliseconds, and many seconds if a step looks at the rest of the file for each part."""
    raw = _full_of(part, 200_000, codec)
    began = time.process_time()
    read_xml(raw)
    assert time.process_time() - began < 2


@pytest.mark.parametrize("part", ["&#4;", "&#4;x", "\x04", "<!---->", "<![CDATA[]]>"])
@pytest.mark.parametrize("codec", ["utf-8", "utf-16", "windows-1252"])
def test_memory_stays_within_a_few_times_the_file(part: str, codec: str) -> None:
    """The parser's own buffers are up to 4 MB. With every piece kept until the end it would be 36 times the file."""
    raw = _full_of(part, 2_000_000, codec)
    assert _peak(raw) < 6 * len(raw) + 4_000_000


def test_a_tree_that_was_refused_is_gone_before_the_next_is_built() -> None:
    elements = b"<b/>" * 20_000
    gc.disable()  # so that nothing but the code lets go of it
    try:
        once, twice = (_peak(b"<a>" + elements + end + b"</a>") for end in (b"", b"&#4;"))
    finally:
        gc.enable()
    assert twice < 1.5 * once
