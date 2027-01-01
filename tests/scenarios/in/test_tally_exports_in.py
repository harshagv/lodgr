"""What Tally really writes: an export with Tally's reserved words in it, Tally's own answer, and what is no export.

The rules are in tests/m2_support.py item 4, "What Tally really writes" (Team 1, 2027-01-01); what the connector does with an
answer is in tests/scenarios/in/test_bank_reco_in.py. Golden: in-reco-2026q2 (documents/tally_daybook_2026q2_reserved_words.xml,
the same in UTF-16, and sim/tally.json; README section 6). They hold the books of the golden export, so every figure and every
cited voucher is the one of expected/bank_reco.json, unless a test says which voucher it changed.
Sources: https://www.w3.org/TR/xml/#charsets and https://www.w3.org/TR/xml/#sec-references (which characters XML has),
https://help.tallysolutions.com/xml-integration/ and https://help.tallysolutions.com/pre-requisites-for-integrations/ (requests,
answers, STATUS), CLAUDE.md non-negotiables 4 and 5.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from itertools import cycle
from pathlib import Path
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden, load_json
from tests.m2_support import (
    as_sorted,
    document_bytes,
    expected,
    expected_entry,
    ingest,
    normalise,
    reconcile,
    require_list,
    result_data,
    seed_reco_firm,
    upload_ok,
)

DATASET = "in-reco-2026q2"
BANK = ["bank_2026-07.csv", "bank_2026-08.csv", "bank_2026-09.csv"]
PLAIN = "tally_daybook_2026q2.xml"
RESERVED = "tally_daybook_2026q2_reserved_words.xml"
RESERVED_UTF16 = "tally_daybook_2026q2_reserved_words_utf16.xml"
EXPECTED = expected(DATASET, "bank_reco.json")
QUARTER = (EXPECTED["period_start"], EXPECTED["period_end"])
KEYS = {
    "matched": ("amount", "book_date", "bank_date", "lineage"),
    "mismatches": ("category", "amount", "book_amount", "bank_amount", "book_date", "bank_date", "lineage"),
}
CLIENT = load_json(golden(DATASET) / "clients.json")["clients"][0]
EXPORT = document_bytes(DATASET, RESERVED).decode()
ANSWER = str(
    load_json(golden(DATASET) / "sim" / "tally.json")["narmada-hardware-as-tally-answers"]["export_xml"]
)
LEDGER = "ZZZ Bank Current Account"
NARRATION = "Paid to ZZZ Steel Traders by chq 000101"


class Company:
    """The golden company over and over, each time as a client of its own in one firm, with books of the test's making."""

    def __init__(self, h: Harness) -> None:
        self.h = h
        self.tenant_id, _ = seed_reco_firm(h, DATASET)
        self.clients = 0

    def client(self, **profile: str) -> str:
        self.clients += 1
        client_id = f"in-reco-tally-{self.clients}"
        self.h.seed_client(self.tenant_id, client_id, CLIENT["name"], "in", CLIENT["registration_id"])
        r = self.h.put_profile(self.tenant_id, client_id, {**CLIENT["profile"], **profile})
        assert r.status_code == 200, r.text[:300]
        return client_id

    def reconcile(self, export: bytes | None, **profile: str) -> tuple[dict[str, Any], dict[str, str]]:
        """The bank reconciliation of the quarter with these books: an upload, or without one the Tally connector."""
        client_id = self.client(**profile)
        names, books = ([*BANK, PLAIN], {PLAIN: export}) if export is not None else (BANK, {})
        files = ingest(self.h, self.tenant_id, client_id, DATASET, names, books)
        return reconcile(self.h, self.tenant_id, client_id, "bank", *QUARTER), files

    def types(self, files: dict[str, bytes]) -> dict[str, str | None]:
        """What Intake takes each file for. It has to say so of each: no task fails, and an unknown file is named."""
        client_id, found = self.client(), {}
        uploads = {
            name: upload_ok(self.h, self.tenant_id, client_id, name, raw) for name, raw in files.items()
        }
        self.h.drain()
        for name, body in uploads.items():
            task = self.h.task(self.tenant_id, str(body["task_id"]))
            assert task["status"] == "done", (name, task["status"], str(task["error"])[:200])
            result = task["result"] or {}
            found[name] = (result.get("data") or {}).get("doc_type")
            if found[name] == "unknown":
                assert task["outcome"] == "unknown", (name, task["summary"])
                assert result.get("missing") == [f"document:{body['document_id']}"], name
        return found


@pytest.fixture
def company(harness: Harness) -> Company:
    return Company(harness)


def _change(text: str, *changes: tuple[str, str]) -> str:
    for old, new in changes:
        assert text.count(old) == 1, (text.count(old), old)
        text = text.replace(old, new)
    return text


def _vouchers(text: str) -> list[str]:
    found = re.findall(r"<VOUCHER .*?</VOUCHER>", text, re.DOTALL)
    assert len(found) == 14
    return found


def _with(changes: dict[int, list[tuple[str, str]]]) -> str:
    """The export with ``old`` as ``new`` in these vouchers, counted from 1 as ``voucher:<n>`` is."""
    vouchers = _vouchers(EXPORT)
    return _change(
        EXPORT, *((vouchers[n - 1], _change(vouchers[n - 1], *some)) for n, some in changes.items())
    )


def _ledger(name: str) -> tuple[str, str]:
    return f"<LEDGERNAME>{LEDGER}</LEDGERNAME>", f"<LEDGERNAME>{name}</LEDGERNAME>"


def _party(name: str) -> tuple[str, str]:
    """The party of vouchers 8 and 9, one payment of 10 August entered twice."""
    return (
        "<PARTYLEDGERNAME>Cauvery Electricals</PARTYLEDGERNAME>",
        f"<PARTYLEDGERNAME>{name}</PARTYLEDGERNAME>",
    )


def _narration(text: str) -> tuple[str, str]:
    """Their narration."""
    return "<NARRATION>Paid to Cauvery Electricals by RTGS</NARRATION>", f"<NARRATION>{text}</NARRATION>"


def _says(text: str) -> bytes:
    """The export with ``text`` as a narration that nothing is compared with."""
    return _change(EXPORT, (f"<NARRATION>{NARRATION}</NARRATION>", f"<NARRATION>{text}</NARRATION>")).encode()


def _assert_books(
    ran: tuple[dict[str, Any], dict[str, str]],
    matched: list[dict[str, Any]] = EXPECTED["matched"],
    mismatches: list[dict[str, Any]] = EXPECTED["mismatches"],
    through: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The run is ok with exactly these pairs and mismatches; ``through`` is the connector whose vouchers they cite."""
    task, files = ran
    assert task["outcome"] == "ok", (task["summary"], (task["result"] or {}).get("missing"))
    data = result_data(task)
    for key, want in (("matched", matched), ("mismatches", mismatches)):
        if through:
            want = [
                {
                    **m,
                    "lineage": [
                        {**through, "locator": r["locator"]} if r["file"] == PLAIN else r
                        for r in m["lineage"]
                    ],
                }
                for m in want
            ]
        got = [normalise(m, KEYS[key], files) for m in require_list(data, key, task)]
        assert as_sorted(got) == as_sorted([expected_entry(m, KEYS[key]) for m in want]), key
    return data


def _of(voucher: int) -> dict[str, Any]:
    """The golden pair or mismatch that cites this voucher."""
    ref = {"file": PLAIN, "locator": f"voucher:{voucher}"}
    [entry] = [m for m in [*EXPECTED["matched"], *EXPECTED["mismatches"]] if ref in m["lineage"]]
    return dict(entry)


def _without_books(voucher: int) -> dict[str, Any]:
    """What is said of the bank line of a golden pair once its voucher is not on the bank's ledger."""
    pair = _of(voucher)
    return {
        "category": "missing_in_books",
        "amount": pair["amount"],
        "book_amount": None,
        "bank_amount": pair["amount"],
        "book_date": None,
        "bank_date": pair["bank_date"],
        "lineage": [r for r in pair["lineage"] if r["file"] != PLAIN],
    }


# -- characters that XML does not have -------------------------------------------------------------


@pytest.mark.parametrize("name", [RESERVED, RESERVED_UTF16])
def test_export_with_reserved_words_gives_the_golden_reconciliation(company: Company, name: str) -> None:
    """Golden: in-reco-2026q2 (both files, README section 6; expected/bank_reco.json). Source: the finding that Tally writes
    ``&#4;`` before the words it reserves, which XML 1.0 forbids (https://www.w3.org/TR/xml/#sec-references). Every pair,
    mismatch and total is the golden one and cites the same vouchers, though masters stand before them; the bytes that are
    stored are those of the upload, with their own hash and size."""
    raw = document_bytes(DATASET, name)
    task, files = company.reconcile(raw)
    data = _assert_books((task, files))
    assert {k: data["totals"].get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]
    [document_id] = [i for i, n in files.items() if n == PLAIN]
    base = f"/api/clients/in-reco-tally-{company.clients}/documents/{document_id}"
    headers = company.h.headers(company.tenant_id)
    meta = company.h.api.get(base, headers=headers).json()
    assert (meta["sha256"], meta["size"]) == (hashlib.sha256(raw).hexdigest(), len(raw))
    assert company.h.api.get(f"{base}/content", headers=headers).content == raw


def test_golden_exports_with_reserved_words_are_the_golden_books() -> None:
    """Golden: in-reco-2026q2. Harness check: the two files are one text in two encodings, and what Lodgr reads of a voucher
    (its date, party, narration, ledgers and amounts) is what stands in the plain golden export, also in Tally's answer."""
    read = re.compile(r"<(DATE|PARTYLEDGERNAME|NARRATION|LEDGERNAME|AMOUNT)>(.*?)</\1>")
    utf16 = document_bytes(DATASET, RESERVED_UTF16)
    assert utf16.startswith(b"\xff\xfe") and utf16.decode("utf-16").replace("\r\n", "\n") == EXPORT
    plain = [read.findall(v) for v in _vouchers(document_bytes(DATASET, PLAIN).decode())]
    for text in (EXPORT, ANSWER):
        assert [read.findall(v) for v in _vouchers(text)] == plain
        assert all("&#4; Not Applicable" in v for v in _vouchers(text))
    assert "<PARENT>&#4; Primary</PARENT>" in EXPORT


# Numbers of no character of XML 1.0: control characters, halves of a character, two that Unicode never gives out, and what
# lies past the last one.
_NONE = [*range(9), 11, 12, *range(14, 32), 0xD800, 0xDFFF, 0xFFFE, 0xFFFF, 0x110000, 10**20]
_RAW = "".join(map(chr, [*range(9), 11, 12, *range(14, 32), 0xFFFE, 0xFFFF]))


def test_reserved_words_are_read_in_every_spelling_and_encoding(company: Company) -> None:
    """Source: https://www.w3.org/TR/xml/#charsets, production [2], and #sec-references, production [66]. Golden: in-reco-2026q2.
    Whatever XML 1.0 does not have is replaced: as a reference, decimal or hexadecimal, with leading zeros and of any length, and
    as the character itself, in text and in the value of an attribute. So it is in each encoding in which the same file is read
    without such characters."""
    cafe = _change(EXPORT, (NARRATION, "Paid to Café Kaveri\x04 by chq 000101"))
    files = {
        "decimal.xml": _says("".join(f"&#{n};" for n in _NONE)),
        "hexadecimal.xml": _says("".join(f"&#x{n:x};&#x{n:X};" for n in _NONE)),
        "leading-zeros.xml": _says("&#0004; &#x0004; &#000000000000000000004;"),
        "five-thousand-digits.xml": _says(f"&#{'9' * 5000}; &#{'0' * 5000}4; &#x{'f' * 5000};"),
        "itself.xml": _says(_RAW),
        "itself-in-utf-16.xml": b"\xff\xfe" + _says(_RAW).decode().encode("utf-16-le"),
        "attribute.xml": _change(EXPORT, ('<LEDGER NAME="ZZZ', '<LEDGER NAME="&#4; ZZZ')).encode(),
        "utf-8-with-its-mark.xml": b"\xef\xbb\xbf" + cafe.encode(),
        "utf-16-big-end-first.xml": b"\xfe\xff"
        + f'<?xml version="1.0" encoding="UTF-16"?>{cafe}'.encode("utf-16-be"),
        "utf-16-without-its-mark.xml": cafe.encode("utf-16-le"),
        "windows-1252.xml": b'<?xml version="1.0" encoding="windows-1252"?>\n' + cafe.encode("windows-1252"),
    }
    assert company.types(files) == dict.fromkeys(files, "ledger_export")


def test_reserved_name_is_never_a_name_of_the_firm(company: Company) -> None:
    """Golden: in-reco-2026q2. Source: in Tally "&#4; Primary" is a reserved name and "Primary" is one that the firm made up.
    The vouchers of 7 and 15 July, 5 and 18 August are booked on ledgers that look like the bank's and have such a character
    before the name, at its end or in the place of a space. They are other ledgers, so the four bank lines are missing in the
    books. The second payment of 10 August has a party that looks like that of the first: no duplicate, but one that the bank
    does not have."""
    export = _with(
        {
            3: [_ledger(f"&#4; {LEDGER}")],
            4: [_ledger(f"&#4;{LEDGER}")],
            7: [_ledger(LEDGER.replace(" ", "&#4;", 1))],
            10: [_ledger(f"{LEDGER}\x04")],
            9: [_party("&#4; Cauvery Electricals")],
        }
    )
    moved = [3, 4, 7, 10]
    _assert_books(
        company.reconcile(export.encode()),
        [m for m in EXPECTED["matched"] if m not in [_of(n) for n in moved]],
        [
            *[m for m in EXPECTED["mismatches"] if m != _of(9)],
            {**_of(9), "category": "missing_in_bank"},
            *[_without_books(n) for n in moved],
        ],
    )


def test_names_are_what_they_were_beside_reserved_words(company: Company) -> None:
    """Golden: in-reco-2026q2. Source: https://www.w3.org/TR/xml/#sec-references: "&#8211;", "&#x20B9;", "&#10;" and "&amp;" are
    characters that XML has. A bank ledger whose name is written with them is the one that the profile names. And one name is
    one name however its reserved character is written, so the second payment of 10 August is still the duplicate of the first."""
    export = _with(
        {
            8: [_party("&#4; Cauvery &amp; Sons &#8377;"), _narration("Bill 7&#10;by&#9;RTGS")],
            9: [_party("&#x04; Cauvery &#38; Sons \u20b9"), _narration("Bill 7\nby\tRTGS")],
        }
    )
    names = cycle(
        [
            "ZZZ Bank &#8211; S&amp;P (&#x20B9;)",
            "ZZZ Bank \u2013 S&#38;P (\u20b9)",
            "&#0000000090;ZZ&#x0000000020;Bank &#x2013; S&#x26;P (&#8377;)",
        ]
    )
    export = re.sub(f"(?<=<LEDGERNAME>){LEDGER}(?=<)", lambda _: next(names), export)
    _assert_books(company.reconcile(export.encode(), tally_bank_ledger="ZZZ Bank \u2013 S&P (\u20b9)"))


def test_reserved_character_in_an_amount_is_no_amount(company: Company) -> None:
    """Golden: in-reco-2026q2. Source: CLAUDE.md non-negotiable 5. The payment of 7 July has ``4&#4;5000.00`` on the bank's
    ledger. That is not 45000.00: the run is ``unknown`` and names the export."""
    amount = "<AMOUNT>45000.00</AMOUNT>"
    task, files = company.reconcile(_with({3: [(amount, amount.replace("45", "4&#4;5"))]}).encode())
    assert task["outcome"] == "unknown", task["summary"]
    [document_id] = [i for i, n in files.items() if n == PLAIN]
    assert (task["result"] or {}).get("missing") == [f"document:{document_id}"]


def test_nothing_else_is_repaired(company: Company) -> None:
    """Golden: in-reco-2026q2 (the export with reserved words, with one fault each). Source: CLAUDE.md non-negotiable 5. Only the
    characters that XML does not have are replaced, each by one that stays. A file that is broken in another way is ``unknown``
    and named, and no reference, tag or name comes into being because something was taken out."""
    files = {
        "cut-off.xml": EXPORT[: len(EXPORT) // 2].encode(),
        "last-tag-missing.xml": EXPORT.removesuffix("</ENVELOPE>\n").encode(),
        "tag-not-closed.xml": _change(EXPORT, (f"{NARRATION}</NARRATION>", NARRATION)).encode(),
        "ampersand.xml": _says("Rent & electricity"),
        "name-of-html.xml": _says("Rent&nbsp;July"),
        "reference-without-its-end.xml": _says("&#4 Rent"),
        "reference-without-a-number.xml": _says("&#; Rent"),
        "reference-with-a-capital-x.xml": _says("&#X4; Rent"),
        "reference-in-a-reference.xml": _says("Rent &#&#4;65;"),
        "character-in-a-reference.xml": _says("Rent &#\x0465;"),
        "character-in-a-name-of-xml.xml": _says("Rent &a\x04mp; July"),
        "character-in-a-tag.xml": EXPORT.replace("<VOUCHER ", "<VOU\x04CHER ").encode(),
        "character-before-a-tag-name.xml": _says("Rent<\x04/NARRATION><NARRATION>"),
        "entity.xml": b'<!DOCTYPE ENVELOPE [<!ENTITY own "&#4; Primary">]>' + _says("&own;"),
        "dtd.xml": b"<!DOCTYPE ENVELOPE>" + EXPORT.encode(),
        "bytes-of-another-encoding.xml": _says("Paid to Café Kaveri").decode().encode("windows-1252"),
        "says-it-is-another-encoding.xml": b'<?xml version="1.0" encoding="UTF-16"?>' + EXPORT.encode(),
    }
    assert company.types(files) == dict.fromkeys(files, "unknown")


def test_references_without_end_do_not_hold_the_worker_up(company: Company) -> None:
    """Source: CLAUDE.md "Data protection": an upload is untrusted. Golden: in-reco-2026q2. A client user can fill a file with such
    references: 400,000 of them; 50,000 one inside the other; or one with 100,000 zeros, which never ends or ends at last. Each
    file is looked at in less than ten seconds of computing. The first and the last are exports, the others are not."""
    files = {
        "many.xml": _says("&#4;" * 400_000),
        "one-inside-the-other.xml": _says("&#" * 50_000 + "4;" * 50_000),
        "never-ends.xml": _says("&#" + "0" * 100_000),
        "ends-at-last.xml": _says("&#" + "0" * 100_000 + "4;"),
    }
    took, found = {}, {}
    for name, raw in files.items():
        started = time.process_time()
        found |= company.types({name: raw})
        took[name] = time.process_time() - started
    assert {name: seconds for name, seconds in took.items() if seconds >= 10} == {}
    assert found == dict(zip(files, ["ledger_export", "unknown", "unknown", "ledger_export"], strict=True))


# -- how much a file may hold (ISS-0148) ------------------------------------------------------------

RESERVED_WORD = "<VOUCHERTYPENAME>&#4; Not Applicable</VOUCHERTYPENAME>"
ELEVEN = '<a b="" c="" d="" e="" f="" g="" h="" i="" j="" k=""/>'  # an element and ten attributes


def _holds(inside: str) -> bytes:
    """An envelope with a voucher, which is an export whatever else is in it."""
    return f"<ENVELOPE><VOUCHER/>{inside}</ENVELOPE>".encode()


def _nested(depth: int) -> str:
    """Elements in each other that make a file ``depth`` deep, the envelope being the first."""
    return "<a>" * (depth - 1) + "</a>" * (depth - 1)


def test_a_file_with_more_elements_than_any_export_is_unknown(company: Company) -> None:
    """Source: tests/m2_support.py item 4, "How much a file may hold": at most 1,000,000 elements and attributes together (ISS-0148); CLAUDE.md
    "Data protection": an upload is untrusted. Golden: in-reco-2026q2 README section 6, where an export of 25 MB has about 600,000. The files
    have 4 to 6 MB and no fault but this: 1,100,000 empty elements; 100,000 elements with ten attributes each, which
    is as much; and the same behind a reserved word, for which the file is read a second time. One with 880,000 is an export, also with
    the reserved word at its end, where all of them have been read once before."""
    files = {
        "elements.xml": _holds("<a/>" * 1_100_000),
        "attributes.xml": _holds(ELEVEN * 100_000),
        "attributes-behind-a-reserved-word.xml": _holds(RESERVED_WORD + ELEVEN * 100_000),
        "fewer-before-a-reserved-word.xml": _holds(ELEVEN * 80_000 + RESERVED_WORD),
    }
    want = dict.fromkeys(files, "unknown") | {"fewer-before-a-reserved-word.xml": "ledger_export"}
    assert company.types(files) == want


def test_a_file_with_elements_deeper_in_each_other_than_any_export_is_no_export(
    harness_factory: Callable[..., Harness], start_simulator: Callable[[Path], str], tmp_path: Path
) -> None:
    """Source: tests/m2_support.py item 4, "How much a file may hold": at most 100 deep (ISS-0148). Golden: in-reco-2026q2, whose exports are 7
    and 8 deep. A file that is 100 deep is an export, one of 101 is ``unknown``, also behind a reserved word. So it is with the
    answer that Tally gives to a program: the golden one with such elements beside its vouchers is no books, and ``connector.tally`` is missing."""
    answer = _change(NO_WORDS, (" <BODY>\n", f" {_nested(101)}\n <BODY>\n"))
    (tmp_path / "tally.json").write_text(json.dumps({"deep": {"export_xml": answer}}), encoding="utf-8")
    company = Company(harness_factory(LODGR_SIM_URL=start_simulator(tmp_path)))
    files = {
        "100.xml": _holds(_nested(100)),
        "101.xml": _holds(_nested(101)),
        "101-behind-a-reserved-word.xml": _holds(RESERVED_WORD + _nested(101)),
    }
    assert company.types(files) == dict.fromkeys(files, "unknown") | {"100.xml": "ledger_export"}
    task, _ = company.reconcile(None, tally_company="deep")
    assert (task["outcome"], (task["result"] or {}).get("missing")) == ("unknown", ["connector.tally"])


# -- the envelope ----------------------------------------------------------------------------------

FAILED = """<ENVELOPE>
 <HEADER>
  <VERSION>1</VERSION>
  <STATUS>0</STATUS>
 </HEADER>
 <BODY>
  <DATA>
   <STATUS.LIST>
    <STATUS>
     <CODE>123</CODE>
     <DESC>Invalid Request</DESC>
    </STATUS>
   </STATUS.LIST>
  </DATA>
 </BODY>
</ENVELOPE>
"""
# Tally's answer without the reserved words, so that only its envelope is at issue.
NO_WORDS = ANSWER.replace("&#4; ", "")
DATA = NO_WORDS[NO_WORDS.index("  <DATA>") : NO_WORDS.index("</DATA>") + len("</DATA>\n")]
NO_VOUCHER = _change(NO_WORDS, (DATA, "  <DATA>\n  </DATA>\n"))
REQUEST = """<ENVELOPE>
 <HEADER>
  <VERSION>1</VERSION>
  <TALLYREQUEST>Export</TALLYREQUEST>
  <TYPE>Data</TYPE>
  <ID>DayBook</ID>
 </HEADER>
 <BODY>
  <DESC>
   <STATICVARIABLES>
    <SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>
   </STATICVARIABLES>
  </DESC>
 </BODY>
</ENVELOPE>
"""
ONE = "<STATUS>1</STATUS>"


def test_an_export_is_an_envelope_with_vouchers_whatever_its_header_says(company: Company) -> None:
    """Golden: in-reco-2026q2 (sim/tally.json, README section 6). Source: https://help.tallysolutions.com/xml-integration/: the header
    of an answer has VERSION and STATUS, that of a request TALLYREQUEST, TYPE and ID. Saved as a file, Tally's answer is an
    export like the one that a person makes; so is one with a header of both kinds, with the vouchers in a COLLECTION, or
    with no header at all."""
    header = NO_WORDS[NO_WORDS.index(" <HEADER>") : NO_WORDS.index(" <BODY>")]
    collection = DATA.replace("<DATA>", "<DATA><COLLECTION>").replace("</DATA>", "</COLLECTION></DATA>")
    files = {
        "answer.xml": NO_WORDS,
        "both-kinds-of-header.xml": _change(NO_WORDS, (ONE, f"<TALLYREQUEST>Import</TALLYREQUEST>{ONE}")),
        "collection.xml": _change(NO_WORDS, (DATA, re.sub(r"</?TALLYMESSAGE.*?>", "", collection))),
        "no-header.xml": _change(NO_WORDS, (header, "")),
    }
    found = company.types({name: text.encode() for name, text in files.items()})
    assert found == dict.fromkeys(files, "ledger_export")


def test_failed_answer_request_or_list_without_a_voucher_is_no_export(company: Company) -> None:
    """Golden: in-reco-2026q2. Sources: https://help.tallysolutions.com/xml-integration/ (STATUS 1 is success, 0 is failure),
    https://help.tallysolutions.com/pre-requisites-for-integrations/ (-1, 0 or 1), CLAUDE.md non-negotiable 5. With a STATUS other than 1
    Tally says that the request failed, also where vouchers stand in the answer: they may be a part of what was asked for.
    Without a voucher a request, a list of masters and an answer about a time without entries look alike."""
    masters = EXPORT[: EXPORT.index("<VOUCHER ")] + EXPORT[EXPORT.rindex("</VOUCHER>") + len("</VOUCHER>") :]
    files = {
        "failed.xml": FAILED,
        "failed-with-vouchers.xml": _change(NO_WORDS, (ONE, "<STATUS>0</STATUS>")),
        "status-below-nought.xml": _change(NO_WORDS, (ONE, "<STATUS>-1</STATUS>")),
        "answer-without-a-voucher.xml": NO_VOUCHER,
        "request.xml": REQUEST,
        "masters.xml": masters,
        "no-envelope.xml": _change(NO_WORDS, ("<ENVELOPE>", "<MESSAGE>"), ("</ENVELOPE>", "</MESSAGE>")),
    }
    assert "&#4; Primary" in masters
    found = company.types({name: text.encode() for name, text in files.items()})
    assert found == dict.fromkeys(files, "unknown")


# -- the connector ---------------------------------------------------------------------------------


def test_books_from_tallys_own_answer_are_the_golden_ones(
    harness_factory: Callable[..., Harness], start_simulator: Callable[[Path], str]
) -> None:
    """Golden: in-reco-2026q2 (sim/tally.json, company narmada-hardware-as-tally-answers: VERSION and STATUS in the header, no
    TALLYREQUEST, reserved words in every voucher). Source: https://help.tallysolutions.com/xml-integration/. Without an uploaded
    export the books come from the connector: the golden pairs, mismatches and totals, each book entry cited as
    ``{"connector": "tally", "locator": "voucher:<n>"}``."""
    company = Company(harness_factory(LODGR_SIM_URL=start_simulator(golden(DATASET) / "sim")))
    ran = company.reconcile(None, tally_company="narmada-hardware-as-tally-answers")
    data = _assert_books(ran, through={"connector": "tally"})
    assert {k: data["totals"].get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]


def test_answer_that_is_no_export_is_never_an_empty_one(
    harness_factory: Callable[..., Harness], start_simulator: Callable[[Path], str], tmp_path: Path
) -> None:
    """Golden: in-reco-2026q2 (its bank statements). Sources: https://help.tallysolutions.com/xml-integration/ (the failure template),
    CLAUDE.md non-negotiable 5. If Tally answers that the request failed, without a voucher, with half a file or in an encoding
    that Lodgr does not know, the run is ``unknown`` for want of ``connector.tally``. Read as books without an entry, it would
    make every line of the bank statements one that is missing in the books."""
    answers = {
        "failed": FAILED,
        "failed-with-vouchers": _change(NO_WORDS, (ONE, "<STATUS>0</STATUS>")),
        "no-voucher": NO_VOUCHER,
        "half": NO_WORDS[: len(NO_WORDS) // 2],
        "encoding": f'<?xml version="1.0" encoding="x-tally"?>\n{NO_WORDS}',
    }
    served = {name: {"export_xml": text} for name, text in answers.items()}
    (tmp_path / "answers").mkdir()
    (tmp_path / "answers" / "tally.json").write_text(json.dumps(served), encoding="utf-8")
    company = Company(harness_factory(LODGR_SIM_URL=start_simulator(tmp_path / "answers")))
    for name in answers:
        task, _ = company.reconcile(None, tally_company=name)
        assert task["outcome"] == "unknown", (name, task["summary"])
        result = task["result"] or {}
        assert result.get("missing") == ["connector.tally"], name
        assert {"matched", "mismatches", "totals"} & set(result.get("data") or {}) == set(), name
