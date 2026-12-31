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
here beside parsing takes linear time and a few times the memory of the file, whatever is in it. The parser's tree can
take far more (six million tiny elements), so that of a file which it refused is gone before the next one is built.
"""

from __future__ import annotations

import re
from codecs import BOM_UTF8, BOM_UTF16_BE, BOM_UTF16_LE
from xml.etree.ElementTree import Element, ParseError, TreeBuilder
from xml.parsers.expat import errors

from defusedxml.ElementTree import DefusedXMLParser  # type: ignore[import-untyped]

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
        parser = DefusedXMLParser(target=TreeBuilder(), encoding=encoding, forbid_dtd=True)
        parser.parser.XmlDeclHandler = self._first_line
        try:
            parser.feed(file)
            self.root = parser.close()
        except ParseError as fault:
            # A file that ends for it at the first character (behind a byte order mark: the second) is no XML, but JSON, say.
            self.at_a_character = fault.code in _AT_A_CHARACTER and fault.position > (1, 1)
        except (LookupError, ValueError, RecursionError):
            pass  # an encoding that Python does not have, or the parser cannot use; a DTD (defusedxml: a ValueError)
        finally:
            # The library holds the tree of a file that it refused in a circle of references. Without this it would lie
            # beside the tree of the next attempt until Python looks for circles.
            vars(parser).clear()

    def _first_line(self, version: str, encoding: str | None, standalone: int) -> None:
        if encoding is not None and len(encoding) > _LONGEST_NAME:
            raise LookupError("no encoding has a name of this length")
        self.encoding = encoding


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
