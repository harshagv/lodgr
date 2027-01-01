"""The files that a reconciliation did not read (ISS-0121): what is behind tests/scenarios/test_reconciled_without_a_file.py.
Which files each kind could not read, also those that the run itself did not come to; that the list changes nothing else of a
run, and one that is ``ok`` reads no file again for it; that a summary stays within its limit; and that a file that is only
listed was not used."""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_reconcile_bank as india
import test_reconcile_gstr2b_itc as gst
import test_reconcile_ledger_vs_feed as australia
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.agents import AGENTS, AgentContext
from app.config import Settings
from app.documents import DocumentStore
from app.models import Client, ClientProfile, Document, new_id
from app.reconcile import HANDLERS
from app.returns import later_documents
from app.schemas import LONGEST_SUMMARY, AgentResult
from app.task_types import NOT_RECOGNISED, DocType, ReconcileRequested
from app.tenant_data import DocumentInfo, TenantReader, files_not_read
from app.withdrawals import named_documents
from unit.conftest import make_settings

Period = tuple[date, date]
Handle = Callable[[AgentContext, Any], AgentResult]

LETTER = b"Dear Sir\nplease find our invoices\n"  # no format that Intake knows
SEPTEMBER = (date(2026, 9, 1), date(2026, 9, 30))
QUARTER = (date(2026, 7, 1), date(2026, 9, 30))
BOOKS = gst.register_csv(f"{gst.A},X,Invoice,N1,05-09-2026,29,1000.00,0,90.00,90.00,0,1180.00")
OTHER_BOOKS = gst.register_csv(f"{gst.A},X,Invoice,N1,05-09-2026,29,2000.00,0,180.00,180.00,0,2360.00")
GSTR2B = gst.statement(b2b=[{"ctin": gst.A, "inv": [gst.inv("N1")]}])


class Reader(TenantReader):
    """Counts how often it is asked for the content of each file, and does ``meanwhile`` when it has listed the files."""

    def __init__(self, files: Files) -> None:
        super().__init__(files.factory, "firm-a", files.store)
        self.asked: Counter[str] = Counter()
        self.meanwhile = files.meanwhile

    def documents(self, client_id: str, *, sha256: str | None = None) -> list[DocumentInfo]:
        found = super().documents(client_id, sha256=sha256)
        self.meanwhile()
        return found

    def document_content(self, client_id: str, document_id: str) -> bytes | None:
        self.asked[document_id] += 1
        return super().document_content(client_id, document_id)


@dataclass
class Files:
    """The files of a client of firm-a, each stored with the type that Intake gave it, and the runs over them."""

    factory: sessionmaker[Session]
    settings: Settings
    store: DocumentStore = field(init=False)
    asked: Counter[str] = field(default_factory=Counter)  # by the last run
    meanwhile: Callable[[], None] = lambda: None

    def __post_init__(self) -> None:
        self.store = DocumentStore.open(self.settings)
        with self.factory.begin() as s:
            s.get_one(Client, "a-client").registration_id = gst.OWN

    def add(self, doc_type: DocType | None, content: bytes, *, damaged: bool = False) -> str:
        document_id = new_id()
        self.store.put("firm-a", "a-client", document_id, content)
        if damaged:
            (self.settings.documents_dir / f"{document_id}.enc").write_bytes(b"?")
        with self.factory.begin() as s:
            s.add(
                Document(
                    id=document_id,
                    tenant_id="firm-a",
                    client_id="a-client",
                    filename="f",
                    content_type="text/plain",
                    size=len(content),
                    sha256=hashlib.sha256(content).hexdigest(),
                    source="portal",
                    doc_type=doc_type,
                )
            )
        return document_id

    def recognise(self, document_id: str, doc_type: DocType) -> None:
        with self.factory.begin() as s:
            s.scalars(select(Document).where(Document.id == document_id)).one().doc_type = doc_type

    def profile(self, **facts: str) -> None:
        with self.factory.begin() as s:
            s.merge(ClientProfile(client_id="a-client", tenant_id="firm-a", facts=facts))

    def answer(self, handle: Handle, kind: str, period: Period, settings: Settings | None) -> AgentResult:
        reader = Reader(self)
        self.asked = reader.asked
        return handle(
            AgentContext("firm-a", "task", settings or self.settings, reader),
            ReconcileRequested.model_validate(
                {"client_id": "a-client", "kind": kind, "period_start": period[0], "period_end": period[1]}
            ),
        )

    def run(
        self, kind: str, period: Period, settings: Settings | None = None
    ) -> tuple[AgentResult, AgentResult]:
        """What the agent answers, and what the kind says by itself."""
        alone = self.answer(HANDLERS[kind], kind, period, settings)
        return self.answer(AGENTS["reconcile"].handle, kind, period, settings), alone


@pytest.fixture
def files(factory: sessionmaker[Session], settings: Settings) -> Files:
    return Files(factory, settings)


def listed(result: AgentResult, alone: AgentResult) -> list[str]:
    """The files that ``result`` lists. Beside them, and a word in the summary if there are any, it is ``alone``."""
    unread = result.data["unread_documents"]
    assert all(entry == {"document_id": entry["document_id"], "locator": "file"} for entry in unread)
    assert result.data == alone.data | {"unread_documents": unread}
    said = result.summary.removeprefix(alone.summary)
    assert (f" {len(unread)} file(s) " in said and len(said) <= 400) if unread else said == ""
    same = {"data", "summary"}
    assert result.model_dump(exclude=same) == alone.model_dump(exclude=same)
    assert alone.documents_used is not None and result.documents_used == alone.documents_used
    return [entry["document_id"] for entry in unread]


# -- what "not read" means -------------------------------------------------------------------------


def info(document_id: str, content: str, doc_type: DocType | None) -> DocumentInfo:
    return DocumentInfo(document_id, "c", "f", "text/plain", 1, content, "portal", doc_type)


@pytest.mark.parametrize("unknown", NOT_RECOGNISED)
def test_a_file_that_intake_does_not_know_is_not_read_unless_it_knows_its_copy(
    unknown: DocType | None,
) -> None:
    uploads = [
        info("letter", "l", unknown),
        info("copy, known later", "s", unknown),
        info("known", "s", "bank_statement"),
        info("copy, known before", "s", unknown),
        info("letter again", "l", unknown),
    ]
    assert files_not_read(uploads, ["known"]) == ("letter", "letter again", "known")


def test_what_came_after_a_draft_has_the_same_idea_of_a_file_that_nobody_knows() -> None:
    """app.returns.later_documents has it written down by itself."""
    assert later_documents.NOT_RECOGNISED == NOT_RECOGNISED


# -- what each kind could not read -----------------------------------------------------------------


def test_a_match_lists_every_register_and_gstr2b_that_cannot_be_read(files: Files) -> None:
    files.add("purchase_register", BOOKS)
    registers = [files.add("purchase_register", raw) for raw in (b"?", b"??", b"?")]
    files.add("gstr2b", GSTR2B)
    damaged = files.add("gstr2b", GSTR2B + b" ", damaged=True)  # the match itself does not come to it
    statement = files.add("gstr2b", b"?")
    files.add("bank_statement", b"?")
    result, alone = files.run("gstr2b_itc", SEPTEMBER)
    assert result.missing == [f"document:{registers[0]}"]
    assert listed(result, alone) == [*registers, damaged, statement]


def test_registers_that_do_not_fit_together_were_read(files: Files) -> None:
    both = [files.add("purchase_register", raw) for raw in (BOOKS, OTHER_BOOKS)]
    result, alone = files.run("gstr2b_itc", SEPTEMBER)
    assert set(result.missing) == {f"document:{document_id}" for document_id in both}
    assert listed(result, alone) == []
    statement = files.add("gstr2b", b"?")
    assert listed(*files.run("gstr2b_itc", SEPTEMBER)) == [statement]


def test_a_gstr2b_of_another_month_need_not_be_readable_to_its_end(files: Files) -> None:
    files.add("purchase_register", b"?")
    broken = {"b2b": [{"ctin": gst.A, "inv": [gst.inv("N1", txval="many")]}]}
    files.add("gstr2b", gst.statement("082026", **broken))
    of_the_month = files.add("gstr2b", gst.statement(**broken))
    assert listed(*files.run("gstr2b_itc", SEPTEMBER))[1:] == [of_the_month]


def test_a_bank_run_lists_every_statement_and_then_every_export_that_cannot_be_read(files: Files) -> None:
    files.profile(tally_bank_ledger=india.LEDGER)
    exports = [files.add("ledger_export", raw) for raw in (b"?", india.BOOKS, b"??", b"?")]
    files.add("bank_statement", india.JULY)
    assert listed(*files.run("bank", QUARTER)) == [exports[0], *exports[2:]]
    statements = [files.add("bank_statement", raw) for raw in (b"?", b"??", b"?")]
    assert listed(*files.run("bank", QUARTER)) == statements  # the exports are for the next run


@pytest.mark.parametrize(
    ("kind", "good", "missing"),
    [
        ("bank", india.JULY, ["profile.tally_bank_ledger", "document.ledger_export"]),
        ("ledger_vs_feed", australia.STATEMENT, ["profile.xero_organisation"]),
    ],
)
def test_a_run_that_lacks_something_else_lists_the_statements_all_the_same(
    files: Files, kind: str, good: bytes, missing: list[str]
) -> None:
    files.add("bank_statement", good)
    unreadable = [files.add("bank_statement", raw) for raw in (b"?", b"??", b"?")]
    damaged = files.add("bank_statement", good + b"\n", damaged=True)
    letter = files.add(None, LETTER)
    result, alone = files.run(kind, QUARTER)
    assert (result.outcome, result.missing) == ("unknown", missing)
    assert listed(result, alone) == [letter, *unreadable, damaged]


def test_a_file_that_intake_comes_to_when_the_files_are_listed_is_not_read_as_well(files: Files) -> None:
    """One that it comes to after the run has read its first file is a case of the contract."""
    files.add("purchase_register", BOOKS)
    files.add("gstr2b", GSTR2B)
    late = files.add(None, OTHER_BOOKS)
    files.meanwhile = lambda: files.recognise(late, "purchase_register")
    result = files.answer(AGENTS["reconcile"].handle, "gstr2b_itc", SEPTEMBER, None)
    assert (result.outcome, result.data["unread_documents"][0]["document_id"]) == ("ok", late)
    assert late not in files.asked


# -- and nothing else ------------------------------------------------------------------------------


def _matched(files: Files) -> tuple[str, Period]:
    files.add("purchase_register", BOOKS)
    files.add("gstr2b", GSTR2B)
    return "gstr2b_itc", SEPTEMBER


def _without_a_gstr2b(files: Files) -> tuple[str, Period]:
    files.add("purchase_register", BOOKS)
    return "gstr2b_itc", SEPTEMBER


def _reconciled(files: Files) -> tuple[str, Period]:
    files.profile(tally_bank_ledger=india.LEDGER)
    files.add("bank_statement", india.JULY)
    files.add("ledger_export", india.BOOKS)
    return "bank", QUARTER


@pytest.mark.parametrize(
    ("prepare", "outcome"), [(_matched, "ok"), (_without_a_gstr2b, "unknown"), (_reconciled, "ok")]
)
def test_a_run_that_has_read_everything_reads_nothing_again(
    files: Files, prepare: Callable[[Files], Any], outcome: str
) -> None:
    kind, period = prepare(files)
    letters = [files.add(None, LETTER), files.add("unknown", LETTER)]
    result, alone = files.run(kind, period)
    assert (result.outcome, listed(result, alone)) == (outcome, letters)
    assert set(files.asked.values()) == {1}


@pytest.mark.parametrize("kind", ["bank", "ais_26as"])
def test_a_run_that_reconciled_nothing_has_no_list(files: Files, tmp_path: Path, kind: str) -> None:
    """One that is refused, as its connector is not verified, and a kind that is not built."""
    files.profile(tally_bank_ledger=india.LEDGER, tally_company="ZZZ Traders")
    files.add("bank_statement", india.JULY)
    files.add(None, LETTER)
    production = make_settings(tmp_path, LODGR_MODE="production")
    result, alone = files.run(kind, QUARTER, production)
    assert result == alone and result.outcome in ("refused", "not_implemented")


def test_a_file_that_is_only_listed_was_not_used() -> None:
    entry = {"document_id": "listed", "locator": "file"}
    cited = {"matched": [{"lineage": [{"document_id": "cited", "locator": "line:2"}]}]}
    assert named_documents({"unread_documents": [entry]}, ["document:named"]) == {"named"}
    assert named_documents({"unread_documents": [entry], **cited}) == {"cited"}
    assert named_documents({"unread_documents": [entry], "other": [entry]}) == {"listed"}


# -- the summary -----------------------------------------------------------------------------------


def test_the_longest_summary_has_room_for_it(files: Files) -> None:
    days = [date(2024, 1, 1) + timedelta(days=n) for n in range(800)]
    files.profile(tally_bank_ledger=india.LEDGER, tally_company="ZZZ Traders")
    files.add("bank_statement", india.statement(*(f"{d:%d/%m/%Y},X,,{d:%d/%m/%Y},,1.00,5.00" for d in days)))
    letters = [files.add(None, LETTER) for _ in range(12)]
    result, alone = files.run("bank", (days[0], days[-1]))
    assert len(result.data["statement_findings"]) == 799
    assert listed(result, alone) == letters and len(alone.summary) > 3000
    assert len(result.summary) <= LONGEST_SUMMARY


def test_a_summary_without_room_stays_as_it_is(files: Files) -> None:
    """A match names each month without a GSTR-2B, here 34 years of them."""
    files.add("purchase_register", BOOKS)
    letter = files.add("unknown", LETTER)
    result, alone = files.run("gstr2b_itc", (date(1993, 1, 1), date(2027, 3, 31)))
    assert LONGEST_SUMMARY - 300 < len(alone.summary) <= LONGEST_SUMMARY
    assert result.summary == alone.summary
    assert result.data["unread_documents"] == [{"document_id": letter, "locator": "file"}]
