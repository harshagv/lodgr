"""The files that came after a return was drafted (ISS-0143): what is behind ``later_documents`` in tests/m3_support.py
item 6 and tests/scenarios/test_documents_after_the_draft.py. When what is in a file is dated, and that Intake records it;
which files a return of which period lists; that each draft records the list it worked from and nothing else does, whose
record counts, and that nothing changes one; and returns and files from before. Which files a draft was told of is in
test_red_flags.py, beside those it flags; the PostgreSQL races are in test_later_documents_postgres.py."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, select, text, update
from sqlalchemy.exc import DatabaseError
from test_gstr3b import PURCHASE_HEADER, A, line, sales, statement
from test_return_missing import Gaps, gaps  # noqa: F401 - ``gaps`` is a fixture
from test_returns_workflow import OTHER, PAYLOAD
from test_withdrawals import BANK, Firm, _engine, _reader, firm  # noqa: F401 - ``firm`` is a fixture

from app import orchestrator, queue
from app.agents import AGENTS, Agent, AgentContext
from app.api import create_app
from app.db import _APPEND_ONLY
from app.models import (
    Client,
    Document,
    DocumentDates,
    Return,
    ReturnDocumentsTold,
    ReturnMadeFrom,
    ReturnMissing,
    Task,
)
from app.orchestrator import Orchestrator
from app.returns import drafting, service
from app.returns.later_documents import MOST_MONTHS, READ_FOR, dates_of, later_documents
from app.schemas import AgentResult
from app.task_types import DocType, Payload

LETTER = b"Dear Sir\nplease find our invoices\n"  # no format that Intake knows


def sold(*days: str, off: int | None = None) -> bytes:
    """A sales register with a line for each of ``days`` (DD-MM-YYYY); the Total of line ``off`` is not its sum."""
    lines = [line("Taxable", "100.00", cgst="9.00", when=day) for day in days]
    return sales(*_cut(lines, off))


def bought(*days: str, off: int | None = None) -> bytes:
    """The same as a purchase register."""
    lines = [
        f"{A},ZZZ Steel,Invoice,I{i},{day},29,100.00,0.00,9.00,9.00,0.00,118.00" for i, day in enumerate(days)
    ]
    return (PURCHASE_HEADER + "".join(row + "\n" for row in _cut(lines, off))).encode()


def _cut(lines: list[str], off: int | None) -> list[str]:
    if off is not None:
        lines[off] = lines[off].removesuffix("8.00") + "1.00"
    return lines


Register = Callable[..., bytes]
REGISTERS = pytest.mark.parametrize(
    ("register", "doc_type"),
    [(sold, "sales_register"), (bought, "purchase_register")],
    ids=["sales", "books"],
)

# -- when what is in a file is dated --------------------------------------------------------------


@REGISTERS
def test_of_a_register_the_first_and_the_last_day_of_each_month_are_kept(
    register: Register, doc_type: DocType
) -> None:
    content = register("30-09-2026", "02-09-2026", "15-09-2026", "31-08-2026", "15-09-2025")
    kept = (("2025-09-15", "2025-09-15"), ("2026-08-31", "2026-08-31"), ("2026-09-02", "2026-09-30"))
    assert dates_of(content, doc_type) == kept
    assert dates_of(register(), doc_type) == ()  # nothing but the header: nothing of any month


@REGISTERS
def test_a_register_that_may_have_been_cut_short_has_no_dates_if_it_is_of_several_months(
    register: Register, doc_type: DocType
) -> None:
    """As in tests/scenarios/in/test_register_totals_in.py rule 2: the last line counts, and a register of one month is of that
    month also if its end is missing."""
    assert dates_of(register("01-08-2026", "02-10-2026", off=-1), doc_type) is None
    both = (("2026-08-01", "2026-08-01"), ("2026-10-02", "2026-10-02"))
    assert dates_of(register("01-08-2026", "02-10-2026", off=0), doc_type) == both
    one = (("2026-08-01", "2026-08-02"),)
    assert dates_of(register("01-08-2026", "02-08-2026", off=-1), doc_type) == one


@REGISTERS
def test_a_register_of_more_months_than_any_has_gets_no_dates(register: Register, doc_type: DocType) -> None:
    """What is kept has a limit, whatever is in the file, and the file is listed then."""
    days = [f"{13 + i % 16:02d}-{1 + i % 12:02d}-{2000 + i // 12}" for i in range(MOST_MONTHS + 1)]
    assert len(dates_of(register(*days[1:]), doc_type) or ()) == MOST_MONTHS
    assert dates_of(register(*days), doc_type) is None
    every_day = [f"{1 + i % 28:02d}-09-2026" for i in range(1000)]
    assert dates_of(register(*every_day), doc_type) == (("2026-09-01", "2026-09-28"),)

    def exchanged(years: int) -> bytes:
        """Of each year March, May and August, and September if day and month are exchanged."""
        days = ("09-03", "08-05", "13-08", "14-08")
        return register(*(f"{day}-{2000 + n}" for n in range(years) for day in days))

    assert len(dates_of(exchanged(MOST_MONTHS // 4), doc_type) or ()) == MOST_MONTHS
    assert dates_of(exchanged(MOST_MONTHS // 4 + 1), doc_type) is None


@REGISTERS
def test_a_register_whose_dates_look_exchanged_may_have_something_of_other_months(
    register: Register, doc_type: DocType
) -> None:
    """ISS-0145. 8 May is 5 August and 9 March is 3 September, which two dates at the end of August show. Without these
    nothing looks exchanged: what the client's other registers have is not known here."""
    march, may = ("2026-03-09", "2026-03-09"), ("2026-05-08", "2026-05-08")
    august, september = ("2026-08-20", "2026-08-24"), ("2026-09-03", "2026-09-03")
    content = register("20-08-2026", "24-08-2026", "08-05-2026", "09-03-2026")
    assert dates_of(content, doc_type) == (march, may, august, september)
    assert dates_of(register("08-05-2026", "09-03-2026"), doc_type) == (march, may)


@pytest.mark.parametrize(
    ("rtnprd", "first", "last"),
    [
        ("092026", "2026-09-01", "2026-09-30"),
        ("022028", "2028-02-01", "2028-02-29"),
        (
            "120000",
            "0000-12-01",
            "0000-12-31",
        ),  # the reader takes any four digits as a year, and no date has this one
    ],
)
def test_a_gstr2b_is_of_its_whole_month(rtnprd: str, first: str, last: str) -> None:
    assert dates_of(statement(rtnprd), "gstr2b") == ((first, last),)


@pytest.mark.parametrize(
    ("content", "doc_type"),
    [
        (sold("01-09-2026").replace(b"100.00", b"1OO.OO"), "sales_register"),
        (bought("01-09-2026").replace(b"100.00", b"1OO.OO"), "purchase_register"),
        (statement("132026"), "gstr2b"),
        (b"\xff\xfe", "sales_register"),
        (BANK, "bank_statement"),
        (b"<ENVELOPE/>", "ledger_export"),
        (LETTER, "unknown"),
    ],
    ids=["sales", "books", "gstr2b", "no-text", "bank", "ledger", "letter"],
)
def test_a_file_that_cannot_be_read_or_that_no_return_reads_has_no_dates(
    content: bytes, doc_type: DocType
) -> None:
    assert dates_of(content, doc_type) is None


# -- what Intake records --------------------------------------------------------------------------


def _dates(firm: Firm) -> list[tuple[str, str, Any]]:  # noqa: F811
    """What is on record, in order: the firm, the file and its dates."""
    with firm.factory() as s:
        rows = s.scalars(select(DocumentDates).order_by(DocumentDates.seq)).all()
    return [(r.tenant_id, r.document_id, r.dates) for r in rows]


def _again(firm: Firm, document_id: str) -> None:  # noqa: F811
    """Let Intake look at the file once more."""
    with firm.factory.begin() as s:
        first = s.scalars(select(Task).where(Task.task_type == "document.received")).all()
        payload = next(t.payload for t in first if t.payload["document_id"] == document_id)
        queue.enqueue(s, tenant_id="firm-a", task_type="document.received", payload=payload, actor="test")
    firm.work()


def test_intake_records_the_dates_beside_the_type_and_nowhere_else(firm: Firm) -> None:  # noqa: F811
    files = [sold("02-09-2026", "30-09-2026"), sold("01-09-2026").replace(b"100.00", b"1OO.OO"), BANK, LETTER]
    ids = [firm.upload(content) for content in files]
    assert _dates(firm) == []
    firm.work()
    september = [["2026-09-02", "2026-09-30"]]
    assert _dates(firm) == [("firm-a", i, d) for i, d in zip(ids, [september, None, None, None], strict=True)]
    with firm.factory() as s:
        for task in s.scalars(select(Task).where(Task.task_type == "document.received")):
            assert task.result is not None and "2026-09" not in str(task.result)
            assert set(task.result) == {"outcome", "summary", "data", "missing", "emits"}


def test_the_type_and_the_dates_are_recorded_together_or_not_at_all(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    firm.upload(sold("02-09-2026"))
    append = orchestrator.audit.append

    def fail(*args: Any, **kwargs: Any) -> Any:
        if kwargs["action"] == "document.classified":
            raise RuntimeError("the disk is full")
        return append(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(orchestrator.audit, "append", fail)
        Orchestrator(firm.factory, firm.settings, worker_id="w").run_once()
    with firm.factory() as s:
        assert s.scalars(select(Document.doc_type)).all() == [None]
    assert _dates(firm) == []


def _untyped(name: str) -> dict[str, Agent]:
    """The agents, with one that gives its answer as a dict and not as an AgentResult, all that it says beside it included."""

    class Untyped(Agent):
        info = AGENTS[name].info

        def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
            typed = AGENTS[name].handle(ctx, payload)
            beside = {"documents_told": typed.documents_told, "document_dates": typed.document_dates}
            assert any(said is not None for said in beside.values())
            answer: Any = typed.model_dump() | beside | {"made_from": {}}
            return answer  # type: ignore[no-any-return]

    return {**AGENTS, name: Untyped()}


def test_an_untyped_answer_has_said_no_dates(firm: Firm) -> None:  # noqa: F811
    document = firm.upload(sold("02-09-2026"))
    agents = _untyped("intake")
    assert Orchestrator(firm.factory, firm.settings, agents=agents, worker_id="w").run_once() is not None
    assert _dates(firm) == [("firm-a", document, None)]


# -- which files a return lists -------------------------------------------------------------------


def _listed(ret: dict[str, Any]) -> list[str] | None:
    entries = ret["later_documents"]
    return None if entries is None else [entry["document_id"] for entry in entries]


def test_the_files_that_each_form_is_made_from_are_known() -> None:
    assert set(READ_FOR) == {form for _, form in drafting.COMPUTATIONS}


@pytest.mark.parametrize(
    ("form", "first", "last", "expected"),
    [
        ("GSTR-3B", "2026-09-01", "2026-09-30", "september both 2b cut-short long letter new"),
        ("GSTR-3B", "2026-08-01", "2026-08-31", "both cut-short long letter new"),
        ("GSTR-3B", "2026-10-01", "2026-10-31", "october both cut-short long letter new"),
        ("GSTR-3B", "2026-07-01", "2026-09-30", "september both 2b cut-short long letter new"),
        ("GSTR-3B", "2026-09-30", "2026-09-30", "september 2b cut-short long letter new"),
        ("GSTR-3B", "2026-09-05", "2026-09-06", "september 2b cut-short long letter new"),
        ("GSTR-3B", "2026-12-01", "2026-12-31", "cut-short long letter new"),
        ("GSTR-3B", "2025-09-01", "2025-09-30", "cut-short long letter new"),
        ("BAS", "2026-07-01", "2026-09-30", "letter new"),
    ],
    ids=[
        "september",
        "august",
        "october",
        "a-quarter",
        "the-last-day",
        "two-days-without-a-line",
        "another-month",
        "another-year",
        "bas",
    ],
)
def test_a_return_lists_what_may_be_dated_in_its_period(
    firm: Firm,  # noqa: F811
    form: str,
    first: str,
    last: str,
    expected: str,
) -> None:
    """For a few days of a month a register of other days of it is listed as well: one too many, never one too few. A file of more
    months than are kept is listed on every return, like one that cannot be read."""
    long = [f"01-{1 + i % 12:02d}-{1990 + i // 12}" for i in range(MOST_MONTHS + 1)]
    files = {
        "september": bought("02-09-2026", "30-09-2026"),
        "october": sold("01-10-2026", "31-10-2026"),
        "both": sold("31-08-2026", "01-09-2026", "02-10-2026"),
        "2b": statement(),
        "cut-short": sold("01-03-2026", "02-04-2026", off=-1),
        "long": bought(*long),
        "bank": BANK,
        "letter": LETTER,
    }
    ids = {firm.upload(content): name for name, content in files.items()}
    firm.work()
    ids[firm.upload(sold("01-10-2026"))] = "new"  # Intake has not looked at it
    with firm.factory() as s:
        ret = Return(
            tenant_id="firm-a",
            client_id="a-client",
            form=form,
            period_start=date.fromisoformat(first),
            period_end=date.fromisoformat(last),
        )
        entries = later_documents(s, ret, ())
        assert " ".join(ids[entry["document_id"]] for entry in entries) == expected
        two = [document for document, name in ids.items() if name in ("letter", "cut-short")]
        left = " ".join(name for name in expected.split() if name not in ("letter", "cut-short"))
        assert " ".join(ids[entry["document_id"]] for entry in later_documents(s, ret, two)) == left


def test_only_this_clients_files_are_listed(firm: Firm) -> None:  # noqa: F811
    """Nor does a record of another firm say anything of a file. No request can make one like that."""
    with firm.factory.begin() as s:
        s.add(Client(id="c-client", tenant_id="firm-a", name="C Client", jurisdiction="in"))
    firm.draft()
    ours = firm.upload(sold("01-10-2026"))  # nothing of September
    for client, auth in (("c-client", firm.manager), ("b-client", {"X-Lodgr-Tenant": "firm-b"})):
        with TestClient(create_app(firm.settings)) as api:
            files = {"file": ("s.csv", sold("01-09-2026"), "text/csv")}
            assert api.post(f"/api/clients/{client}/documents", headers=auth, files=files).status_code == 201
    firm.work()
    assert _listed(firm.ret()) == []
    with firm.factory.begin() as s:
        s.add(DocumentDates(tenant_id="firm-b", document_id=ours, dates=[["2026-09-01", "2026-09-30"]]))
    assert _listed(firm.ret()) == []


def test_what_intake_found_last_counts(firm: Firm) -> None:  # noqa: F811
    """A file is looked at again if somebody asks for it, and Lodgr may read by then what it could not read before, or the
    other way round."""
    firm.draft()
    first, second = firm.upload(sold("02-10-2026")), firm.upload(sold("01-10-2026"))
    firm.work()
    assert _listed(firm.ret()) == []
    with firm.factory.begin() as s:
        s.add(DocumentDates(tenant_id="firm-a", document_id=first, dates=None))
    assert _listed(firm.ret()) == [first]
    with firm.factory.begin() as s:
        s.add(DocumentDates(tenant_id="firm-a", document_id=second, dates=[["2026-09-01", "2026-09-02"]]))
    shown = firm.ret()
    assert _listed(shown) == [first, second]  # in the order of the uploads, each once
    _again(firm, first)
    assert _listed(firm.ret()) == [second]
    _again(firm, second)
    assert _listed(firm.ret()) == [] and len(_dates(firm)) == 6


def test_opening_a_return_asks_no_more_often_for_many_files_than_for_one(firm: Firm) -> None:  # noqa: F811
    firm.draft()
    asked: list[str] = []
    engine = _engine(firm.factory)

    def note(_conn: Any, _cursor: Any, sql: str, *_: Any) -> None:
        asked.append(sql)

    def opened(files: int) -> int:
        for _ in range(files):
            firm.upload(sold("01-09-2026"))
        firm.work()
        with firm.factory() as s:
            ret = s.scalars(select(Return)).one()
            asked.clear()
            event.listen(engine, "before_cursor_execute", note)
            view = service.return_view(s, ret)
            event.remove(engine, "before_cursor_execute", note)
        assert view.later_documents is not None
        return len(view.later_documents)

    assert opened(1) == 1
    once = len(asked)
    assert opened(11) == 12 and len(asked) == once


# -- a draft works from one list ------------------------------------------------------------------


def test_a_held_list_is_all_that_a_run_gets_of_the_clients_files(firm: Firm) -> None:  # noqa: F811
    gone, kept = firm.upload(sold("01-09-2026")), firm.upload(LETTER)
    reader = _reader(firm)
    held = reader.hold_documents("a-client")
    assert [(d.id, d.doc_type) for d in held] == [(gone, None), (kept, None)]
    assert firm.withdraw(gone).status_code == 200
    firm.upload(BANK)
    firm.work()  # Intake looks at them
    assert reader.documents("a-client") == held == reader.hold_documents("a-client")
    assert reader.documents("a-client", sha256=held[1].sha256) == held[1:]
    assert reader.documents("a-client", sha256="0" * 64) == []
    assert reader.document_content("a-client", gone) == sold("01-09-2026")  # it was told of it
    assert reader.documents("b-client") == []  # of that client nothing is held
    assert [d.id for d in _reader(firm).documents("a-client")] != [d.id for d in held]  # the next run


# -- what is recorded, and which record counts ----------------------------------------------------


def _told(firm: Firm) -> list[tuple[str, list[str]]]:  # noqa: F811
    """What is on record, in order: the task that drafted, and the files it was told of."""
    with firm.factory() as s:
        rows = s.scalars(select(ReturnDocumentsTold).order_by(ReturnDocumentsTold.seq)).all()
    return [(r.task_id, r.document_ids) for r in rows]


def test_each_draft_records_the_list_it_worked_from_and_nothing_else_does(firm: Firm, gaps: Gaps) -> None:  # noqa: F811
    """All drafts give the same version. An edit is no draft, and the return goes by the list of the last one."""
    tasks = [firm.draft()["id"]]
    first = firm.ret()
    files = [firm.upload(sold("01-09-2026")), firm.upload(bought("01-09-2026"))]
    firm.work()
    assert _listed(first) == [] and _listed(firm.ret()) == files
    assert _listed(firm.edit(known="1.00")) == files
    assert firm.draft()["outcome"] == "refused"  # over an entry by hand
    assert _listed(firm.edit(known=None)) == files and len(_told(firm)) == 1
    tasks.append(firm.draft()["id"])
    again = firm.ret()
    assert (again["version"], _listed(again)) == (first["version"], [])
    assert (
        _listed(firm.edit(known="1.00")) == []
    )  # the version of the edit above, before whose draft nothing was there
    assert _listed(firm.edit(known=None)) == []
    assert _told(firm) == [(tasks[0], []), (tasks[1], files)]
    with firm.factory() as s:
        owners = set(s.execute(select(ReturnDocumentsTold.tenant_id, ReturnDocumentsTold.return_id)).all())
        assert owners == {("firm-a", s.scalars(select(Return)).one().id)}


def test_a_failed_attempt_records_no_list(
    firm: Firm,  # noqa: F811
    gaps: Gaps,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The version and the list it was made from are one transaction."""
    firm.draft()
    late = firm.upload(LETTER)
    firm.work()
    before, records = firm.ret(), _told(firm)
    append = service.audit.append

    def fail(*args: Any, **kwargs: Any) -> Any:
        if kwargs["action"] == "return.drafted":
            raise RuntimeError("the disk is full")
        return append(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(service.audit, "append", fail)
        assert firm.draft()["status"] != "done"
    assert (firm.ret(), _told(firm)) == (before, records) and _listed(before) == [late]


def test_what_is_said_of_a_version_that_was_read_stays_true_after_a_redraft(firm: Firm, gaps: Gaps) -> None:  # noqa: F811
    """A reader has the version, and which files came after it is asked for a moment later. A redraft in between that gives
    another version, with the file in it, says nothing of the one the reader has."""
    firm.draft()
    late = firm.upload(LETTER)
    firm.work()
    with firm.factory() as s:
        ret = s.scalars(select(Return)).one()
        current, _ = service.current_content(s, ret)
        s.rollback()  # another transaction, as each statement has its own view on PostgreSQL
        gaps.lacking = {OTHER: "document:other"}
        firm.draft()
        listed, _ = service.files_of(s, ret, current)
        assert listed is not None and [entry["document_id"] for entry in listed] == [late]
    assert _listed(firm.ret()) == []


@pytest.mark.parametrize("table", [ReturnDocumentsTold, DocumentDates])
def test_the_records_are_append_only(firm: Firm, table: type[Any]) -> None:  # noqa: F811
    firm.upload(sold("01-09-2026"))
    firm.draft()
    before = (_told(firm), _dates(firm))
    assert table.__tablename__ in _APPEND_ONLY and all(before)
    with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
        s.execute(update(table).values(tenant_id="firm-b"))
    with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
        s.execute(delete(table))
    assert (_told(firm), _dates(firm)) == before


def test_the_list_is_no_part_of_the_task_or_the_content_and_an_untyped_answer_says_nothing(
    firm: Firm,  # noqa: F811
) -> None:
    """After an answer that is no AgentResult nobody knows what the draft was told of: null, and not that nothing came. Nor
    what it was made from, although it said so."""
    document = firm.upload(LETTER)
    task, ret = firm.draft(), firm.ret()
    assert [told for _, told in _told(firm)] == [[document]]
    assert set(task["result"]) == {"outcome", "summary", "data", "missing", "emits"}
    assert "documents_told" not in str(task) and "documents_told" not in str(ret)
    with firm.factory.begin() as s:
        again = {"tenant_id": "firm-a", "task_type": "return.draft_requested", "payload": PAYLOAD}
        task_id = queue.enqueue(s, **again, actor="test", requested_by=firm.preparer_id).id  # type: ignore[arg-type]
    agents = _untyped("returns_prep")
    assert Orchestrator(firm.factory, firm.settings, agents=agents, worker_id="w").run_once() == task_id
    with firm.factory() as s:
        assert s.get_one(Task, task_id).status == "done"
    assert _listed(firm.ret()) is firm.ret()["made_from"] is None and len(_told(firm)) == 1


# -- returns and files from before ----------------------------------------------------------------


def _started_without(firm: Firm, *tables: str) -> TestClient:  # noqa: F811
    """Lodgr started on the database as the version before left it, which had none of ``tables``."""
    with _engine(firm.factory).begin() as conn:
        for table in tables:
            conn.execute(text(f"DROP TABLE {table}"))
    return TestClient(create_app(firm.settings))


def test_a_start_on_an_existing_database_adds_the_tables_and_a_return_says_null(
    firm: Firm,  # noqa: F811
    gaps: Gaps,  # noqa: F811
) -> None:
    """What its draft was told of is not known, through uploads and edits too, until the return is drafted again."""
    firm.draft()
    version = firm.ret()["version"]
    with _started_without(firm, "return_documents_told", "document_dates") as firm.api:
        assert _listed(firm.ret()) is None
        firm.upload(sold("01-09-2026"))
        firm.work()
        assert _listed(firm.ret()) is None
        assert _listed(firm.edit(known="1.00")) is None
        assert _listed(firm.edit(known=None)) is None
        firm.draft()
        again = firm.ret()
        assert (again["version"], _listed(again)) == (version, [])
        assert _listed(firm.edit(known="1.00")) == []


def test_a_file_that_intake_looked_at_before_dates_were_kept_is_listed_until_it_looks_again(
    firm: Firm,  # noqa: F811
) -> None:
    """Of a register of another month, and never that nothing came. A bank statement is of no use to the return all the same."""
    firm.draft()
    october, _bank = firm.upload(sold("01-10-2026")), firm.upload(BANK)
    firm.work()
    assert _listed(firm.ret()) == []
    with _started_without(firm, "document_dates") as firm.api:
        assert _listed(firm.ret()) == [october]
        _again(firm, october)
        assert _listed(firm.ret()) == []


def _by_an_old_worker(firm: Firm) -> dict[str, str]:  # noqa: F811
    """The return drafted again by a worker of the code before, as one can be while an upgrade is under way. Whose draft it is."""
    with firm.factory.begin() as s:
        ret, record = s.scalars(select(Return)).one(), s.scalars(select(ReturnMissing)).one()
        task = {c.key: getattr(s.get_one(Task, record.task_id), c.key) for c in Task.__table__.columns}
        s.add(Task(**task | {"id": "of-the-old-worker"}))
        s.flush()
        whose = {"tenant_id": ret.tenant_id, "return_id": ret.id, "task_id": "of-the-old-worker"}
        s.add(ReturnMissing(**whose, version=ret.version, missing=[]))
        return whose


def test_after_a_draft_by_a_worker_that_keeps_no_list_nobody_knows(firm: Firm) -> None:  # noqa: F811
    """The list of the draft before it is not that of the last one."""
    firm.draft()
    assert _listed(firm.ret()) == []
    _by_an_old_worker(firm)
    assert _listed(firm.ret()) is None


@pytest.mark.parametrize("theirs", ["tenant_id", "return_id"])
def test_a_record_of_another_firm_or_return_says_nothing_of_this_one(firm: Firm, theirs: str) -> None:  # noqa: F811
    """No request can make a row like these."""
    firm.draft()
    whose = _by_an_old_worker(firm)
    with firm.factory.begin() as s:
        own = s.scalars(select(Return)).one()
        copied = {c.key: getattr(own, c.key) for c in Return.__table__.columns}
        s.add(Return(**copied | {"id": "another", "form": "BAS"}))
        s.flush()
        other = {"tenant_id": "firm-b", "return_id": "another"}[theirs]
        s.add(ReturnDocumentsTold(**whose | {theirs: other}, document_ids=[]))
        s.add(ReturnMadeFrom(**whose | {theirs: other}, made_from={}))
    shown = firm.api.get(f"/api/returns/{whose['return_id']}", headers=firm.preparer).json()
    assert _listed(shown) is shown["made_from"] is None
