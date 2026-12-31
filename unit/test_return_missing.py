"""What a return lacks, recorded each time a version becomes its current one (ISS-0066): what is behind
``missing`` in tests/m3_support.py item 6 and tests/scenarios/test_missing_after_a_redraft.py. What is recorded
and when, that the last record of a version counts, that nothing changes one, and a return from before there
was a record. The PostgreSQL races are in test_return_missing_postgres.py."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DatabaseError
from test_returns import RULE
from test_returns_workflow import KNOWN, OTHER
from test_withdrawals import Firm, _engine, _flag, firm  # noqa: F401 - ``firm`` is a fixture

from app.api import create_app
from app.db import _APPEND_ONLY
from app.models import Return, ReturnMissing, ReturnVersion
from app.returns import drafting, service
from app.returns.content import DocumentLine, Figure

BOTH = {KNOWN: "document.sales_register", OTHER: "document.gstr2b"}
ENTERED = {"known": "1.00", "other": "2.00"}


class Gaps:
    """A GSTR-3B of two figures, each computed (0.00) unless ``lacking`` says what it lacks."""

    def __init__(self) -> None:
        self.lacking: dict[str, str] = {}

    def __call__(self, request: drafting.DraftRequest) -> drafting.FormDraft:
        ref = request.rule(RULE).ref
        assert ref is not None
        line = DocumentLine(document_id="register", locator="line:9")
        figures = tuple(
            Figure.unknown(field, field, (ref,))
            if field in self.lacking
            else Figure.computed(field, field, Decimal("0.00"), (ref,), (line,))
            for field in (KNOWN, OTHER)
        )
        missing = tuple(self.lacking[f] for f in (KNOWN, OTHER) if f in self.lacking)
        return drafting.FormDraft(figures, ("6.1",), missing, ())


@pytest.fixture
def gaps(firm: Firm, monkeypatch: pytest.MonkeyPatch) -> Iterator[Gaps]:  # noqa: F811
    form = Gaps()
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), form)
    yield form


def _draft(firm: Firm, gaps: Gaps, lacking: dict[str, str]) -> dict[str, Any]:  # noqa: F811
    """The return drafted (again) lacking that: what it says is what the task says."""
    gaps.lacking = lacking
    task, ret = firm.draft(), firm.ret()
    assert ret["missing"] == task["result"]["missing"] == list(lacking.values())
    assert (ret["version"], ret["outcome"]) == (task["result"]["data"]["version"], task["outcome"])
    return ret


def _records(firm: Firm) -> list[tuple[str, bool, list[str]]]:  # noqa: F811
    """What is on record, in order: the version, whether a draft made it, and what it lacked."""
    with firm.factory() as s:
        rows = s.scalars(select(ReturnMissing).order_by(ReturnMissing.seq)).all()
    return [(r.version, r.task_id is not None, r.missing) for r in rows]


def _upgraded(firm: Firm) -> TestClient:  # noqa: F811
    """This code started on the database as an installation from before ISS-0066 left it."""
    with _engine(firm.factory).begin() as conn:
        conn.execute(text("DROP TABLE return_missing"))
    return TestClient(create_app(firm.settings))


def test_the_summary_of_a_draft_has_what_the_form_adds_to_it(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ISS-0104: how a person learns from the task what to do about a supplier's credit note."""
    form = Gaps()
    monkeypatch.setitem(
        drafting.COMPUTATIONS,
        ("in", "GSTR-3B"),
        lambda request: dataclasses.replace(form(request), remark=" One note is not matched."),
    )
    said = "2 figures (0 unknown); 1 rows not prepared in this pass. One note is not matched. Recorded as"
    assert said in firm.draft()["summary"]


# -- what is recorded -----------------------------------------------------------------------------


def test_each_time_a_version_becomes_the_current_one_is_a_row_of_its_own(firm: Firm, gaps: Gaps) -> None:  # noqa: F811
    """The version comes again and lacks something else, for a draft and for the same entry after it. The row of the
    version, which approvals and exports rest on, is written once and never again."""
    first, then = {OTHER: "document:one"}, {OTHER: "document:two"}
    drafted = _draft(firm, gaps, first)["version"]
    edited = firm.edit(known="1.00")["version"]
    entered = firm.edit(other="2.00")
    assert (entered["missing"], entered["outcome"]) == ([], "ok")
    assert firm.edit(known=None, other=None)["missing"] == ["document:one"]
    assert _draft(firm, gaps, then)["version"] == drafted
    again = firm.edit(known="1.00")
    assert (again["version"], again["missing"]) == (edited, ["document:two"])
    assert _records(firm) == [
        (drafted, True, ["document:one"]),
        (edited, False, ["document:one"]),
        (entered["version"], False, []),
        (drafted, False, ["document:one"]),
        (drafted, True, ["document:two"]),
        (edited, False, ["document:two"]),
    ]
    with firm.factory() as s:
        ret = s.scalars(select(Return)).one()
        owners = set(s.execute(select(ReturnMissing.tenant_id, ReturnMissing.return_id)).tuples())
        assert owners == {("firm-a", ret.id)}
        rows = s.execute(
            select(ReturnVersion.version, ReturnVersion.missing).order_by(ReturnVersion.seq)
        ).all()
    assert [tuple(r) for r in rows] == [
        (drafted, ["document:one"]),
        (edited, ["document:one"]),
        (entered["version"], []),
    ]


@pytest.mark.parametrize("between", [None, {}, BOTH], ids=["no-draft", "a-complete-one", "one-lacking-more"])
def test_a_clear_after_every_figure_was_entered_says_what_the_last_draft_lacked(
    firm: Firm,  # noqa: F811
    gaps: Gaps,
    between: dict[str, str] | None,
) -> None:
    """Not what an earlier draft did: the last one gives the version of the first again, so the newest row in
    return_versions is that of the draft between them, if there was one."""
    last = {OTHER: "document:two"}
    version = _draft(firm, gaps, {OTHER: "document:one"})["version"]
    if between is not None:
        _draft(firm, gaps, between)
    assert _draft(firm, gaps, last)["version"] == version
    assert firm.edit(**ENTERED)["missing"] == []
    assert firm.edit(known="3.00")["missing"] == []
    assert firm.edit(other=None)["missing"] == ["document:two"]


def test_a_failed_attempt_records_neither_the_version_nor_what_it_lacks(
    firm: Firm,  # noqa: F811
    gaps: Gaps,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """They are one transaction: what fails after both were written takes both back."""
    _draft(firm, gaps, {OTHER: "document:one"})
    before, records = firm.ret(), _records(firm)
    append = service.audit.append

    def fail(*args: Any, **kwargs: Any) -> Any:
        if kwargs["action"] in ("return.drafted", "return.edited"):
            raise RuntimeError("the disk is full")
        return append(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(service.audit, "append", fail)
        gaps.lacking = BOTH
        assert firm.draft()["status"] != "done"
        with pytest.raises(RuntimeError, match="disk is full"):
            firm.edit(known="1.00")
    assert (firm.ret(), _records(firm)) == (before, records)


def test_the_record_is_append_only(firm: Firm, gaps: Gaps) -> None:  # noqa: F811
    _draft(firm, gaps, BOTH)
    records = _records(firm)
    assert "return_missing" in _APPEND_ONLY and records
    with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
        s.execute(update(ReturnMissing).values(missing=[]))
    with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
        s.execute(delete(ReturnMissing))
    assert _records(firm) == records


@pytest.mark.parametrize("theirs", ["tenant_id", "return_id", "version"])
def test_a_record_of_another_firm_return_or_version_says_nothing_of_this_one(
    firm: Firm,  # noqa: F811
    gaps: Gaps,
    theirs: str,
) -> None:
    """A newer row that is not this return's, or not of its current version. No request can make one like these. Nor
    does an edit read them, or a clear, which asks for the last draft."""
    ret = _draft(firm, gaps, {OTHER: "document:one"})
    url = f"/api/returns/{ret['return_id']}"
    with firm.factory.begin() as s:
        own, record = s.scalars(select(Return)).one(), s.scalars(select(ReturnMissing)).one()
        copied = {c.key: getattr(own, c.key) for c in Return.__table__.columns}
        s.add(Return(**copied | {"id": "another", "form": "GSTR-1"}))
        s.flush()
        row = {
            "tenant_id": own.tenant_id,
            "return_id": own.id,
            "version": own.version,
            "task_id": record.task_id,
        }
        other: dict[str, dict[str, Any]] = {
            "tenant_id": {"tenant_id": "firm-b"},
            "return_id": {"return_id": "another"},
            "version": {"version": "f" * 64, "task_id": None},
        }
        s.add(ReturnMissing(**row | other[theirs], missing=["document:theirs"]))
    found = [firm.api.get(url, headers=firm.preparer).json()]
    for change in ({"amount": "1.00", "note": "client's letter"}, {"clear": True}):
        body = {"version": found[-1]["version"], "figures": [{"field": OTHER, **change}]}
        found.append(firm.api.patch(url, headers=firm.preparer, json=body).json())
    assert [r["missing"] for r in found] == [["document:one"], [], ["document:one"]]


# -- ISS-0094: a source's own text in it is masked, as in the task ---------------------------------

RAW = "876 543 210"  # a TFN with a valid check digit; a source may have it where a code belongs
TAX_TYPE, CURRENCY = f"mapping.xero:RECEIVE/TFN {RAW}", f"mapping.xero:CurrencyCode/TFN {RAW}"
MASKED = [entry.replace(RAW, "••••••210") for entry in (TAX_TYPE, CURRENCY)]


def _stored(firm: Firm) -> str:  # noqa: F811
    """Everything both tables hold of what the return lacked."""
    with firm.factory() as s:
        columns = (ReturnMissing.missing, ReturnVersion.missing, ReturnVersion.content)
        return str([list(s.scalars(select(column))) for column in columns])


def test_what_a_return_lacks_is_masked_where_it_is_stored(firm: Firm, gaps: Gaps) -> None:  # noqa: F811
    """After a draft, after edits and in the second draft of one version. The draft's version is that of its figures, so it
    does not depend on this."""
    gaps.lacking = {KNOWN: TAX_TYPE, OTHER: CURRENCY}
    task, ret = firm.draft(), firm.ret()
    assert ret["missing"] == task["result"]["missing"] == MASKED
    assert firm.edit(known="1.00")["missing"] == MASKED  # an edit repeats all, as the entries name no figure
    assert firm.edit(known=None) == ret
    again = firm.draft()
    assert (again["result"]["data"]["version"], firm.ret()["missing"]) == (ret["version"], MASKED)
    assert len(_records(firm)) == 4 and RAW not in _stored(firm)


def test_an_edit_does_not_repeat_what_was_stored_unmasked_before(
    firm: Firm,  # noqa: F811
    gaps: Gaps,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rows of the code before cannot be changed, so the return says what they do until its next edit or draft."""
    gaps.lacking = {KNOWN: TAX_TYPE, OTHER: CURRENCY}
    with monkeypatch.context() as m:
        m.setattr(service, "mask_text", lambda text: text)
        firm.draft()
    assert firm.ret()["missing"] == [TAX_TYPE, CURRENCY]
    assert firm.edit(known="1.00")["missing"] == MASKED
    assert firm.edit(known=None)["missing"] == MASKED


def test_a_reason_without_an_identifier_stays_word_for_word(firm: Firm, gaps: Gaps) -> None:  # noqa: F811
    """Nor does masking change which upload an entry names, which the flag for a withdrawn document reads."""
    document = firm.upload(b"one")
    for entry in (
        f"document:{document}",
        "document.sales_register",
        "ruling.gstr2b_reverse_charge",
        "mapping.sales_register:Credit Note/Regular",
        "mapping.xero:RECEIVE/TAX001",
        "mapping.xero:LineAmountTypes/(none)",
        "match.gstr2b_credit_note:29ZZZCS1001A1ZG/SS/CN/0032",
        "rule.in.gst.gstr3b.table_4_a_5",
    ):
        assert _draft(firm, gaps, {OTHER: entry})["missing"] == [entry]


# -- returns from before --------------------------------------------------------------------------


@pytest.mark.parametrize("all_entered", [False, True], ids=["unknown", "all-entered"])
def test_a_start_on_an_existing_database_adds_the_table_and_a_return_says_what_it_said(
    firm: Firm,  # noqa: F811
    gaps: Gaps,
    all_entered: bool,
) -> None:
    """Before the upgrade the version came again, so its row says what the first draft lacked. That stays, through
    edits too, until the return is drafted again."""
    version = _draft(firm, gaps, {OTHER: "document:one"})["version"]
    _draft(firm, gaps, {OTHER: "document:two"})
    if all_entered:
        firm.edit(**ENTERED)
    with _upgraded(firm) as firm.api:
        now = firm.ret()
        assert (now["missing"], _records(firm)) == ([] if all_entered else ["document:one"], [])
        assert firm.edit(**ENTERED)["missing"] == []
        assert firm.edit(other=None)["missing"] == ["document:one"]
        cleared = firm.edit(known=None)
        assert (cleared["version"], cleared["missing"]) == (version, ["document:one"])
        assert [made_by_a_draft for _, made_by_a_draft, _ in _records(firm)] == [False] * 3
        assert _draft(firm, gaps, {OTHER: "document:two"})["version"] == version
        assert firm.edit(**ENTERED)["missing"] == []
        assert firm.edit(other=None)["missing"] == ["document:two"]


def test_after_a_draft_by_a_worker_that_records_nothing_a_clear_still_says_what_is_missing(
    firm: Firm,  # noqa: F811
    gaps: Gaps,
) -> None:
    """While an upgrade is under way, a worker of the old code can still store a draft. The last record is then of the
    draft before, which here lacked nothing."""
    _draft(firm, gaps, {OTHER: "document:one"})
    unknown = firm.ret()
    _draft(firm, gaps, {})
    with firm.factory.begin() as s:
        s.scalars(select(Return)).one().version = unknown["version"]
    assert firm.ret()["missing"] == ["document:one"]
    assert firm.edit(other="2.00")["missing"] == []
    assert firm.edit(other=None)["missing"] == ["document:one"]


# -- the flag for a withdrawn document ------------------------------------------------------------


def test_the_flag_follows_what_is_missing_now_and_never_loses_a_document_that_gave_a_figure(
    firm: Firm,  # noqa: F811
) -> None:
    """The version comes again: unreadable was ``one``, now it is ``two``. Entering the figure takes ``two`` out of the
    flag, and neither the document the other figure cites nor the one used without a line."""
    cited, uncited, one, two = (firm.upload(f"{n}".encode()) for n in range(4))
    firm.form.cited, firm.form.uncited, firm.form.unreadable = cited, (uncited,), one
    version = firm.draft()["result"]["data"]["version"]
    firm.form.unreadable = two
    assert firm.draft()["result"]["data"]["version"] == version
    for doc in (cited, uncited, one, two):
        assert firm.withdraw(doc).status_code == 200
    assert (firm.ret()["missing"], _flag(firm.ret())) == ([f"document:{two}"], ([cited, uncited, two], True))
    assert _flag(firm.edit(other="2.00")) == ([cited, uncited], True)
    assert _flag(firm.edit(known="1.00")) == ([cited, uncited], True)
    assert _flag(firm.edit(other=None)) == ([cited, uncited, two], True)
