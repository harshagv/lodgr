"""The one place where an XML file that somebody else wrote goes to a parser (ISS-0118).

Intake, the reader of an uploaded Tally export and the reader of what the Tally connector brings all use
:func:`read_xml` (``app.document_formats.Content.xml``), so the three never differ about a file. The rules are in
tests/m2_support.py item 4, "What Tally really writes".

**Characters that XML does not have.** Tally writes the reference ``&#4;`` before each word that it reserves. XML 1.0
has no such character (https://www.w3.org/TR/xml/#charsets), so the parser refuses the file. Then, and only then, it
gets the file once more, with one U+FFFD in the place of each such character. So a file that it reads as it stands is
never touched. And as nothing is taken out, no tag, name or reference comes into being that was not there: the parser
judges the rest of the file as before.

**The file is untrusted** and may have 25 MB. DTDs, and with them all entities, are forbidden (defusedxml). What is done
here beside parsing takes linear time and a few times the memory of the file, whatever is in it. The elements can take far
more. So the parser stops where a file holds more than any export does ("How much a file may hold" in the same rules,
ISS-0148), and then the file cannot be read, like one with a fault. And the elements of a file that it refused for a
character are gone before it gets the file once more.
"""

from __future__ import annotations

import re
from codecs import BOM_UTF8, BOM_UTF16_BE, BOM_UTF16_LE
from functools import lru_cache
from xml.etree.ElementTree import Element, ParseError, TreeBuilder
from xml.parsers.expat import errors

from defusedxml.ElementTree import DefusedXMLParser  # type: ignore[import-untyped]

from app.documents import MAX_DOCUMENT_BYTES

# How much a file may hold by the rules. An ordinary export of 25 MB has 600,000 elements and attributes together and is 8 deep.
MAX_ELEMENTS_AND_ATTRIBUTES = 1_000_000
MAX_DEPTH = 100
# The parser hands over a tag, a comment or an instruction only when it has all of it, and nobody can count in it before. So
# reading ends when one has not ended for longer than this, as the rules allow.
_LONGEST_TAG = 1024 * 1024
# In front of each name the parser writes that of its namespace. With a long one a short file becomes very long, so there are two
# limits more. An export, whose only namespace is "TallyUDF", is far below both.
# The letters of all names of elements and attributes together, each as often as it is written:
_MAX_LETTERS_OF_NAMES = MAX_DOCUMENT_BYTES
# What the parser takes for itself, beside the elements: 75 to 125 bytes for each different name, by its version. So 800,000 of them
# fit, and no export comes near.
_MAX_FOR_THE_PARSER = 96 * 1024 * 1024

_PIECE = 1024 * 1024  # what the parser gets at a time

# What the parser says at a character that XML does not have, if it stands there as itself, and if as a reference. It says
# the first of other faults as well.
_AT_A_CHARACTER = {errors.codes[errors.XML_ERROR_INVALID_TOKEN], errors.codes[errors.XML_ERROR_BAD_CHAR_REF]}
# No encoding has a name as long as that. Python keeps each name that it was asked for and does not know, for as long as the
# process runs, also one of 25 MB.
_LONGEST_NAME = 100

_REPLACEMENT = "\ufffd".encode()
# Each control character that XML does not have becomes the first of them, NUL.
_CONTROLS = bytes(0 if code < 0x20 and code not in b"\t\n\r" else code for code in range(256))
# A reference to a character by its number (the group), or a part of the file in which "&#4;" is only text: a CDATA section,
# a comment, an instruction. A part that never ends goes on to the end of the file, so that none is looked through twice.
_REFERENCE_OR_PART = re.compile(
    rb"&#(x[0-9A-Fa-f]++|[0-9]++);"
    rb"|<!\[CDATA\[.*?(?:\]\]>|\Z)|<!--.*?(?:-->|\Z)|<\?.*?(?:\?>|\Z)",
    re.DOTALL,
)


def read_xml(raw: bytes) -> Element | None:
    """The root element of the XML file ``raw``; None if it cannot be read."""
    first = _Attempt(raw)
    if first.root is not None or not first.at_a_character:
        return first.root
    try:
        replaced = _replaced(_in_utf8(raw, first.encoding))
    except UnicodeError:
        return None
    return None if replaced is None else _Attempt(replaced, "utf-8").root


class _Attempt:
    """What the parser makes of a file, in the encoding that the file says it has or, if one is given, in that one."""

    root: Element | None = None
    encoding: str | None = None  # the one that the first line names
    at_a_character = False  # whether it stopped at what may be a character that XML does not have

    def __init__(self, file: bytes | bytearray, encoding: str | None = None) -> None:
        parser = DefusedXMLParser(target=_Elements(), encoding=encoding, forbid_dtd=True)
        parser.parser.XmlDeclHandler = self._first_line
        parser.parser.DefaultHandlerExpand = None  # not for what _Elements passes over: it would cut the text
        if hasattr(parser.parser, "SetAllocTrackerActivationThreshold"):  # expat 2.7.2 and later
            parser.parser.SetAllocTrackerActivationThreshold(_MAX_FOR_THE_PARSER)
            parser.parser.SetAllocTrackerMaximumAmplification(1.0)
        try:
            _feed(parser, file)
            self.root = parser.close()
        except ParseError as fault:
            # A file that ends for it at the first character (behind a byte order mark: the second) is no XML, but JSON, say.
            self.at_a_character = fault.code in _AT_A_CHARACTER and fault.position > (1, 1)
        except (LookupError, ValueError, RecursionError):
            pass  # an encoding that Python does not have, or the parser cannot use; a DTD (defusedxml: a ValueError); too much
        finally:
            # The library holds the tree of a file that it refused in a circle of references. Without this it would lie
            # beside the tree of the next attempt until Python looks for circles.
            vars(parser).clear()

    def _first_line(self, version: str, encoding: str | None, standalone: int) -> None:
        if encoding is not None and len(encoding) > _LONGEST_NAME:
            raise LookupError("no encoding has a name of this length")
        self.encoding = encoding


class _Elements:
    """Builds the elements as the library does, and raises ValueError where the file holds too much.

    It has no methods for comments and instructions, as they are no elements. The library's own ``TreeBuilder`` drops them too, but
    at each it adds the text before it to what came earlier. With three million of them that takes minutes."""

    def __init__(self) -> None:
        builder = TreeBuilder()
        self._start, self._end = builder.start, builder.end
        self.data, self.close = builder.data, builder.close
        self._held = self._depth = self._letters = 0

    def start_ns(self, prefix: str, uri: str) -> None:
        self._held += 1  # a namespace is declared as an attribute, but ``start`` does not get it among them

    def start(self, tag: str, attributes: dict[str, str]) -> None:
        self._held += 1 + len(attributes)
        self._depth += 1
        self._letters += len(tag) + sum(map(len, attributes))
        if (
            self._held > MAX_ELEMENTS_AND_ATTRIBUTES
            or self._depth > MAX_DEPTH
            or self._letters > _MAX_LETTERS_OF_NAMES
        ):
            raise ValueError("more than any export holds")
        self._start(tag, attributes)

    def end(self, tag: str) -> None:
        self._depth -= 1
        self._end(tag)


def _feed(parser: DefusedXMLParser, file: bytes | bytearray) -> None:
    """Gives the parser the file piece by piece. Raises ValueError at a tag, a comment or an instruction that is too long."""
    view, began = memoryview(file), 0
    for start in range(0, len(file), _PIECE):
        piece = view[start : start + _PIECE]
        parser.feed(piece)
        # Where that begins whose end it waits for. -1 if it did not look at the piece, as there is little new in it.
        began = max(began, parser.parser.CurrentByteIndex)
        # A reference may be of any length, as it is one character. Its "&" is one of two bytes in UTF-16.
        if start + len(piece) - began > _LONGEST_TAG and b"&" not in file[began : began + 2]:
            raise ValueError("a tag, a comment or an instruction without an end")
        # Every name is remembered here as well, which a million of them would make 60 MB.
        parser._names.clear()
        parser.parser.intern.clear()


def _in_utf8(raw: bytes, named: str | None) -> bytes:
    """The file in UTF-8, each character as the parser took it. ``named`` is the encoding that its first line names.

    Raises UnicodeError for a file that the parser would not read without such a character either; and for half of a
    character in UTF-16, which the rules leave open."""
    name = "utf-8" if named is None else named.lower()
    if utf16 := _utf16(raw):
        if named is not None and not name.startswith("utf-16"):
            raise UnicodeError("the first line names another encoding")
        return raw.decode(utf16).encode()
    if name == "utf-8":
        return raw
    single_bytes = raw.removeprefix(BOM_UTF8)
    text = single_bytes.decode(name)
    if len(text) != len(single_bytes):
        raise UnicodeError("Python takes several bytes for one character, the parser each byte for one")
    return text.encode()


def _utf16(raw: bytes) -> str | None:
    """Which UTF-16 the file is in, if it is: by its first two bytes, as the parser tells."""
    if raw.startswith((BOM_UTF16_BE, b"\0")):
        return "utf-16-be"
    if raw.startswith(BOM_UTF16_LE) or raw[1:2] == b"\0":
        return "utf-16-le"
    return None


def _replaced(text: bytes) -> bytearray | None:
    """``text`` (UTF-8) with one U+FFFD in the place of each character that XML does not have; None if it has none."""
    # Not with re.sub: it holds all pieces at once, which is 36 times the size of a file full of references.
    changed, view, done = bytearray(), memoryview(text), 0
    for found in _REFERENCE_OR_PART.finditer(text):
        number = found[1]
        if number is not None and not _xml_has(number):
            changed += view[done : found.start()]
            changed += _REPLACEMENT
            done = found.end()
    changed += view[done:]
    for character in ("\ufffe", "\uffff"):
        changed = changed.replace(character.encode(), _REPLACEMENT)
    changed = changed.translate(_CONTROLS)
    changed = changed.replace(b"\0", _REPLACEMENT)
    return None if changed == text else changed


@lru_cache  # a file can have six million references, and they are mostly to one character
def _xml_has(number: bytes) -> bool:
    """Whether XML 1.0 has the character with this number, written as in a reference: ``8377`` or ``x20B9``."""
    digits, base = (number[1:], 16) if number.startswith(b"x") else (number, 10)
    digits = digits.lstrip(b"0") or b"0"
    if len(digits) > 7:
        return False  # past the last character; and int() refuses a number of very many digits
    code = int(digits, base)
    return (
        code in (0x9, 0xA, 0xD)
        or 0x20 <= code <= 0xD7FF
        or 0xE000 <= code <= 0xFFFD
        or 0x10000 <= code <= 0x10FFFF
    )
