"""A reconciliation names the files of the client that Lodgr could not read (ISS-0121).

What it is for: the purchases of a month come in two files, and the second has a column that Lodgr does not know. The match is ``ok``, and
the invoices of the second file are ``missing_in_register``. A preparer who trusts that books them a second time. A return says that a file
was not read, with a red flag (tests/scenarios/test_documents_not_read.py). A reconciliation that is run by itself now says it as well.
Sources: CLAUDE.md non-negotiable 5 ("if a document is missing or unreadable, say so") and "Data protection". Golden: in-reco-2026q2
(README section 8) and au-reco-2026q1 (README "ISS-0121 variants").

Rules (Team 1, 2027-01-01)
==========================

They hold for ``bank``, ``gstr2b_itc`` and ``ledger_vs_feed`` alike. It is information only: nobody has to acknowledge it, and no figure,
category, outcome or ``missing`` is another one because of it.

1. **Which files.** "Not read" means what it means for a return (rule 1 there). Every upload of the client that is not withdrawn and of which
   one of these is true, whatever the period of the run:
   a. Its ``doc_type`` is ``unknown``, or null because Intake has not looked at it yet. Not one whose bytes are also those of an upload that
      was recognised: then nothing in it is missing from the result.
   b. Intake did recognise it, but this run had to read it and could not: a purchase register or a GSTR-2B for ``gstr2b_itc``, a statement or an
      export for ``bank``, a statement for ``ledger_vs_feed``. ``missing`` names it too, or only the first of several. Here all of
      them are named, so that nobody corrects one file and only then hears of the next. One exception: a bank reconciliation that stops
      at the statements has not come to the books yet, and may leave them to the next run. A run that is ``ok`` has read all it needs.
   - Not a file that the run has no use for, whether it can be read or not: a purchase register beside a bank reconciliation.
   - Each upload counts for itself. Two uploads of one letter are both named, since both have to be withdrawn.
2. **The list.** ``data.unread_documents`` has ``{"document_id", "locator": "file"}`` for each of them, once. There is no file name and nothing
   else from the file: a name can be a person's, and who may read the result can open the file. The list is always there, in a run
   that is ``unknown`` as well, whatever the reason: that is where it helps most ("no purchase register" when there is one that was not read).
   An empty list says that there was no such file. Not promised for a run that was refused.
3. **The summary** is what it is without these files, and beside it says in at most 400 characters how many they are, that nothing in them is in
   the result, and what to do: upload what belongs there in a form that Lodgr reads, have a partner or manager withdraw the one that
   cannot be read, and run it again. It has no id, as a client can have hundreds of such files (every scanned bill is one), and a
   summary of more than 4,000 characters fails its task. Without such a file it has no word of this.
4. **Results that are there already** stay as they are. One from before has no list, so it does not say whether a file was left out. No
   number is raised (tests/scenarios/test_results_of_older_logic.py item 1), as no figure changes: run again, it has the list.
5. **When.** A result says what was so when it was made. A file that Intake comes to while the run is under way is in the result or on the list,
   never in neither and never in both.
6. **A file that only this list names was not used** (tests/scenarios/test_document_withdrawal.py item 5). Withdrawing it flags no result:
   otherwise clearing away one letter would flag every reconciliation that was made while it lay there. One that ``missing``
   names is the reason for it, as before.
7. **What it costs.** A letter or a scanned bill among the uploads is named in every reconciliation of that client, of each kind and
   period, until somebody withdraws it.

NOT COVERED: ``ais_26as``, which is not built. The match inside a GSTR-3B: the return has its red flag. A recognised file that belongs to
another client.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

import pytest

from app.orchestrator import Orchestrator
from tests.acceptance_support import Harness, golden, load_json
from tests.m2_support import document_bytes, result_data
from tests.m3_support import (
    GSTR2B,
    LETTER,
    LETTER_NAME,
    PEOPLE_AU,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    Firm,
    books_in_two,
    put_documents,
    reconciled,
    seed_firm,
    submit_as,
    task_as,
    upload_as,
    while_it_reads,
    with_a_column_more,
    withdraw_ok,
    withdrawn_ids,
    words_of_the_letter,
)

IN_RECO, AU_RECO = "in-reco-2026q2", "au-reco-2026q1"
STATEMENTS = ["bank_2026-07.csv", "bank_2026-08.csv", "bank_2026-09.csv"]
TALLY, AU_STATEMENT = "tally_daybook_2026q2.xml", "bank_statement_2026q1.csv"
PERIODS = {
    "bank": ("2026-07-01", "2026-09-30"),
    "gstr2b_itc": ("2026-09-01", "2026-09-30"),
    "ledger_vs_feed": ("2026-07-01", "2026-09-30"),
}
JULY = ("2026-07-01", "2026-07-31")


def _not_read(task: dict[str, Any]) -> list[str]:
    """The files that the run names as not read, each entry checked (rule 2)."""
    found = result_data(task).get("unread_documents")
    assert isinstance(found, list), (
        "a reconciliation names the client's files that were not read, or says that there are none: "
        f"result.data.unread_documents must be a list, got {found!r} (tests/scenarios/test_reconciled_without_a_file.py)"
    )
    ids = sorted(str(entry.get("document_id")) for entry in found)
    assert [{"document_id": i, "locator": "file"} for i in dict.fromkeys(ids)] == sorted(
        found, key=lambda entry: str(entry.get("document_id"))
    )
    return ids


@dataclass(frozen=True)
class Client:
    """A client of the golden firm of ``dataset``, reconciled while files come and go."""

    h: Harness
    dataset: str
    firm: Firm

    def another(self, client_id: str, **profile: str) -> Client:
        """A new client of the same firm with the golden facts, but for ``profile``."""
        facts = load_json(golden(self.dataset) / "clients.json")["clients"][0]
        self.h.seed_client(
            self.firm.tenant_id, client_id, facts["name"], facts["jurisdiction"], facts["registration_id"]
        )
        answer = self.h.put_profile(self.firm.tenant_id, client_id, facts["profile"] | profile)
        assert answer.status_code == 200, answer.text[:300]
        return replace(self, firm=replace(self.firm, client_id=client_id, files={}))

    def put(self, name: str, content: bytes | None = None) -> str:
        """Upload ``content``, or the golden document ``name``; its id."""
        content = document_bytes(self.dataset, name) if content is None else content
        return put_documents(self.h, self.firm, {name: content})[name]

    def withdraw(self, *documents: str) -> None:
        for document_id in documents:
            withdraw_ok(self.h, self.firm.manager, self.firm.client_id, document_id, "Cannot be read")

    def run(self, kind: str, files: list[str], period: tuple[str, str] | None = None) -> dict[str, Any]:
        """The finished run, which names ``files`` and no other as not read."""
        task = reconciled(self.h, self.firm, kind, period or PERIODS[kind])
        assert _not_read(task) == sorted(files)
        return task

    def again(self, task: dict[str, Any]) -> dict[str, Any]:
        """An earlier run as it is shown now."""
        return task_as(self.h, self.firm.preparer, task["id"])


@pytest.fixture
def client_for(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> Callable[[str], Client]:
    """The golden client of the dataset for a kind of reconciliation, with nothing uploaded."""

    def build(kind: str) -> Client:
        if kind == "ledger_vs_feed":
            h = harness_factory(LODGR_SIM_URL=start_simulator(golden(AU_RECO) / "sim"))
            return Client(h, AU_RECO, seed_firm(h, AU_RECO, PEOPLE_AU))
        h = harness_factory()
        return Client(h, IN_RECO, seed_firm(h, IN_RECO, PEOPLE_IN))

    return build


def _says_so(task: dict[str, Any], before: dict[str, Any], files: list[str]) -> None:
    """``task`` is the run ``before`` but for the list, and for what its summary says of ``files`` (rule 3)."""
    was, now = before["result"], task["result"]
    assert (task["status"], now["outcome"], now["missing"], now["emits"]) == (
        before["status"],
        was["outcome"],
        was["missing"],
        was["emits"],
    )
    assert now["data"] | {"unread_documents": []} == was["data"] | {"unread_documents": []}
    assert was["summary"] in now["summary"], "the summary says all that it says without these files"
    words = now["summary"].replace(was["summary"], "", 1)
    assert re.search(rf"\b{len(files)}\b", words), f"{words!r} does not say how many files were not read"
    assert "upload" in words.lower() and "withdraw" in words.lower(), words
    assert len(words) <= 400 and not [document_id for document_id in files if document_id in words], words


# How a run can end, for each kind: the facts of the client that are others than the golden ones, what is uploaded, and what
# ``missing`` has then (of a file its name). Nothing missing: ok.
WAYS_TO_END: dict[str, list[tuple[dict[str, str], list[str], list[str]]]] = {
    "bank": [
        ({}, [], ["document.bank_statement", "document.ledger_export"]),
        ({}, [STATEMENTS[0], STATEMENTS[2], TALLY], ["document.bank_statement"]),  # none for August
        ({"tally_company": "no-such-company"}, STATEMENTS, ["connector.tally"]),
        ({}, [*STATEMENTS, TALLY], []),
    ],
    "gstr2b_itc": [
        ({}, [], ["document.purchase_register", "document.gstr2b"]),
        (
            {},
            [PURCHASE_REGISTER, "purchase_register_2026-09_debit_note.csv", GSTR2B],  # do not fit together
            [PURCHASE_REGISTER, "purchase_register_2026-09_debit_note.csv"],
        ),
        ({}, [PURCHASE_REGISTER, "gstr2b_092026_reverse_charge.json"], ["ruling.gstr2b_reverse_charge"]),
        ({}, [PURCHASE_REGISTER, GSTR2B], []),
    ],
    "ledger_vs_feed": [
        ({}, [], ["document.bank_statement"]),
        ({"xero_organisation": "no-such-organisation"}, [AU_STATEMENT], ["connector.xero"]),
        ({}, [AU_STATEMENT], []),
    ],
}


@pytest.mark.parametrize("kind", list(WAYS_TO_END))
def test_a_letter_is_named_and_changes_nothing_else(client_for: Callable[[str], Client], kind: str) -> None:
    """Golden: in-reco-2026q2 and au-reco-2026q1. Sources: rules 1a, 2, 3, 6 and 7. However a run ends, with the golden figures or without any
    because something is not there, does not fit or awaits a ruling: with a letter among the uploads it is the same run, and names the
    letter. Neither the letter's name nor its text is in the result. Once it is withdrawn, the result that named it stays as it
    is and is not flagged, and the next run is the first one again."""
    firm = client_for(kind)
    for number, (profile, names, missing) in enumerate(WAYS_TO_END[kind]):
        client = firm.another(f"client-{number}", **profile)
        ids = {name: client.put(name) for name in names}
        before = client.run(kind, [])
        lacks = [f"document:{ids[name]}" if name in ids else name for name in missing]
        assert (before["outcome"], before["result"]["missing"]) == ("unknown" if missing else "ok", lacks)

        letter = client.put(LETTER_NAME, LETTER)
        task = client.run(kind, [letter])
        _says_so(task, before, [letter])
        assert words_of_the_letter(task["result"]) == []

        client.withdraw(letter)
        assert (client.again(task)["result"], withdrawn_ids(client.again(task))) == (task["result"], [])
        assert client.run(kind, [])["result"] == before["result"]


def _of(task: dict[str, Any], category: str) -> list[str]:
    """The amounts of the mismatches of one category."""
    return sorted(m["amount"] for m in result_data(task)["mismatches"] if m["category"] == category)


def _books_with(vouchers: set[int]) -> bytes:
    """The golden Tally export with these of its 14 vouchers, counted from 1."""
    top, *rest = re.split(r"(?=   <TALLYMESSAGE>)", document_bytes(IN_RECO, TALLY).decode())
    last, end = rest[-1].split("  </DATA>", 1)
    messages = [*rest[:-1], last]
    assert len(messages) == 14
    return "".join([top, *(messages[n - 1] for n in sorted(vouchers)), "  </DATA>", end]).encode()


def test_a_bank_reconciliation_that_lacks_a_file_says_so(client_for: Callable[[str], Client]) -> None:
    """Golden: in-reco-2026q2 README section 8, July 2026. Sources: rules 1a and 2; ISS-0121. The statement comes in two files, and the second,
    with the charges of 590.00 of 31 July, has a column "Branch": the closing balance is 520,579.50, which the bank never had at the end of
    a day, nothing is unexplained and no entry speaks of the charges. Then the books come in two files, and the second, with the rent of 30,000.00 and cheque
    000102 of 22,420.50, is cut in half: both payments are missing in the books, beside the charges, which are. Each time the run names the file, and once it
    is there as it should be, the figures are right and no file is named."""
    client = client_for("bank")
    header, *lines = document_bytes(IN_RECO, STATEMENTS[0]).splitlines(keepends=True)
    charges, books = header + lines[4], client.put(TALLY)
    client.put("july-1.csv", header + b"".join(lines[:4]))

    def balance_and_not_booked(files: list[str]) -> tuple[str, str, list[str]]:
        task = client.run("bank", files, JULY)
        assert (task["outcome"], task["result"]["missing"]) == ("ok", [])
        totals = result_data(task)["totals"]
        return (
            totals["closing_balance_per_bank"],
            totals["unexplained_difference"],
            _of(task, "missing_in_books"),
        )

    unread = client.put("july-2.csv", with_a_column_more(charges, "Branch"))
    assert balance_and_not_booked([unread]) == ("520579.50", "0.00", [])
    client.put("july-2-again.csv", charges)
    client.withdraw(unread)
    assert balance_and_not_booked([]) == ("519989.50", "0.00", ["-590.00"])

    second = _books_with({4, 5})
    client.withdraw(books)
    client.put("books-1.xml", _books_with({1, 2, 3, 6}))
    unread = client.put("books-2.xml", second[: len(second) // 2])
    assert balance_and_not_booked([unread]) == ("519989.50", "0.00", ["-22420.50", "-30000.00", "-590.00"])
    client.put("books-2-again.xml", second)
    client.withdraw(unread)
    assert balance_and_not_booked([]) == ("519989.50", "0.00", ["-590.00"])


def _credit(task: dict[str, Any]) -> str:
    return str(result_data(task)["totals"]["eligible_itc"]["total"])


def test_a_match_with_gstr2b_that_lacks_a_file_says_so(client_for: Callable[[str], Client]) -> None:
    """Golden: in-reco-2026q2 README section 8, September 2026. Sources: rules 1a and 2; ISS-0121. The purchases come in two files, and the
    second has a column "Cancelled". Eligible is 61,200.00 in place of 62,600.00, and YD/26/3344 (1,400.00) and MT-7802 (10,800.00) are missing in
    the register beside VL/889 (1,440.00), the only one that is. The run names the file. With the file as it should be the figures are golden."""
    client, (first, second) = client_for("gstr2b_itc"), books_in_two()
    client.put(GSTR2B)
    client.put("books-1.csv", first)
    unread = client.put("books-2.csv", with_a_column_more(second))
    task = client.run("gstr2b_itc", [unread])
    assert (task["outcome"], _credit(task)) == ("ok", "61200.00")
    assert _of(task, "missing_in_register") == ["10800.00", "1400.00", "1440.00"]
    client.put("books-2-again.csv", second)
    client.withdraw(unread)
    task = client.run("gstr2b_itc", [])
    assert (_credit(task), _of(task, "missing_in_register")) == ("62600.00", ["1440.00"])


def _unreadable(name: str, amount: bytes, letters: bytes) -> bytes:
    """A golden document that Intake recognises and nobody can read: one amount in it has letters for zeros."""
    raw = document_bytes(AU_RECO if name == AU_STATEMENT else IN_RECO, name)
    assert raw.count(amount) == 1
    return raw.replace(amount, letters)


_JULY = _unreadable(STATEMENTS[0], b"618000.00", b"618OOO.OO")
_BOOKS = _unreadable(TALLY, b"<AMOUNT>45000.00<", b"<AMOUNT>45OOO.OO<")
_REGISTER = _unreadable(PURCHASE_REGISTER, b"250000.00", b"25OOOO.OO")
_AU = _unreadable(AU_STATEMENT, b"2750.00", b"275O.OO")
# For each kind: the golden documents that can be read, those that cannot, and which of these ``missing`` names.
CANNOT_BE_READ: dict[str, tuple[str, list[str], dict[str, bytes], list[str]]] = {
    "bank-statements": (
        "bank",
        [STATEMENTS[1], TALLY],
        {
            "july.csv": _JULY,
            "july (1).csv": _JULY,
            "september.csv": _unreadable(STATEMENTS[2], b"35400.00", b"354OO.OO"),
        },
        ["july.csv", "september.csv"],
    ),
    "bank-books": ("bank", STATEMENTS, {"books.xml": _BOOKS, "books (1).xml": _BOOKS}, ["books.xml"]),
    "gstr2b_itc": (
        "gstr2b_itc",
        [],
        {
            "books.csv": _REGISTER,
            "books (1).csv": _REGISTER,
            "other books.csv": _unreadable(PURCHASE_REGISTER, b"40000.00", b"4OOOO.OO"),
            "gstr2b.json": _unreadable(GSTR2B, b'"txval": 250000,', b'"txval": "25OOOO",'),
        },
        ["books.csv"],
    ),
    "ledger_vs_feed": ("ledger_vs_feed", [], {"bank.csv": _AU, "bank (1).csv": _AU}, ["bank.csv"]),
}


@pytest.mark.parametrize("case", list(CANNOT_BE_READ))
def test_every_file_that_is_recognised_but_cannot_be_read_is_named(
    client_for: Callable[[str], Client], case: str
) -> None:
    """Golden: in-reco-2026q2 README section 8 and au-reco-2026q1, with letters for zeros in one amount of a file. Sources: rules 1b and 6. The
    run is unknown and ``missing`` names what it named before, of registers the first only. The list has every one of them, each upload of a copy
    and the GSTR-2B that the match did not come to as well, and a letter. Of these the run is flagged for those alone that ``missing`` names,
    once they are withdrawn."""
    kind, readable, unreadable, named = CANNOT_BE_READ[case]
    client = client_for(kind)
    for name in readable:
        client.put(name)
    ids = {name: client.put(name, content) for name, content in {**unreadable, LETTER_NAME: LETTER}.items()}
    task = client.run(kind, list(ids.values()))
    assert (task["outcome"], task["result"]["missing"]) == (
        "unknown",
        [f"document:{ids[name]}" for name in named],
    )
    assert re.search(rf"\b{len(ids)}\b", task["summary"]), task["summary"]
    client.withdraw(*(ids[name] for name in ids if name not in named))
    assert withdrawn_ids(client.again(task)) == []
    client.withdraw(ids[named[0]])
    assert withdrawn_ids(client.again(task)) == [ids[named[0]]]


def test_which_uploads_are_named(client_for: Callable[[str], Client]) -> None:
    """Golden: in-reco-2026q2. Source: rule 1. Two uploads of a letter are both named, by a run of any period, and one when the other is
    withdrawn. A GSTR-2B, and a purchase register that cannot be read, are of no use to a bank reconciliation, so it does not name
    them. Another client's run does not name the letters."""
    client = client_for("bank")
    for name in (*STATEMENTS, TALLY, GSTR2B):
        client.put(name)
    client.put("books.csv", _REGISTER)
    before = client.run("bank", [])
    letters = [client.put(name, LETTER) for name in (LETTER_NAME, "the same.csv")]
    _says_so(client.run("bank", letters), before, letters)
    client.run("bank", letters, ("2026-04-01", "2026-04-30"))
    client.another("client-2").run("bank", [])
    client.withdraw(letters[0])
    client.run("bank", letters[1:])


def _next(client: Client, agents: dict[str, Any] | None = None) -> dict[str, Any]:
    """The match of September, run while Intake has files to look at."""
    start, end = PERIODS["gstr2b_itc"]
    payload = {
        "client_id": client.firm.client_id,
        "kind": "gstr2b_itc",
        "period_start": start,
        "period_end": end,
    }
    queued = submit_as(client.h, client.firm.preparer, "reconcile.requested", payload).json()
    only = frozenset({"reconcile"})
    worker = Orchestrator(client.h.factory, client.h.settings, agents=agents, only_agents=only)
    assert worker.run_once() == queued["id"]
    task = client.again(queued)
    assert task["status"] == "done", task["error"]
    return task


def test_a_file_that_intake_has_not_looked_at_yet_is_named(client_for: Callable[[str], Client]) -> None:
    """Golden: in-reco-2026q2 README section 8. Sources: rules 1a and 5. The second file of the purchases was uploaded, and the match runs before
    Intake does: 61,200.00 is eligible, and the run names the file. It does not name a copy of the first file that waits for Intake as well:
    what is in it is in the result. Once Intake has run, the figures are golden and no file is named."""
    client, (first, second) = client_for("gstr2b_itc"), books_in_two()
    client.put(GSTR2B)
    client.put("books-1.csv", first)
    waiting, _ = (
        upload_as(client.h, client.firm.preparer, client.firm.client_id, name, content)
        for name, content in (("books-2.csv", second), ("books-1 (1).csv", first))
    )
    task = _next(client)
    assert (_credit(task), _not_read(task)) == ("61200.00", [waiting])
    client.h.drain()
    assert _credit(client.run("gstr2b_itc", [])) == "62600.00"


def test_a_file_that_intake_comes_to_during_the_run_is_in_the_result_or_named(
    client_for: Callable[[str], Client],
) -> None:
    """Golden: in-reco-2026q2 README section 8. Source: rule 5. The second file of the purchases and the GSTR-2B wait for Intake, which comes to both
    while the match reads the first file. Each of the two is in the figures, or the run names it, and never both."""
    client, (first, second) = client_for("gstr2b_itc"), books_in_two()
    client.put("books-1.csv", first)
    books, statement = (
        upload_as(client.h, client.firm.preparer, client.firm.client_id, name, content)
        for name, content in (("books-2.csv", second), (GSTR2B, document_bytes(IN_RECO, GSTR2B)))
    )

    def intake() -> None:
        only = frozenset({"intake"})
        while Orchestrator(client.h.factory, client.h.settings, only_agents=only).run_once():
            pass

    task = _next(client, while_it_reads("reconcile", intake))
    named, missing = _not_read(task), task["result"]["missing"]
    assert missing in ([], ["document.gstr2b"])
    assert (statement in named) == (missing == ["document.gstr2b"]), "the GSTR-2B was used, or it is named"
    if not missing:
        assert _credit(task) in ("61200.00", "62600.00")
        assert (books in named) == (_credit(task) == "61200.00"), "the purchases are in the figure, or named"
