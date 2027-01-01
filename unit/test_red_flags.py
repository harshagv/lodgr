"""The red flags that a draft raises about files of the client (ISS-0114): what is behind the contracts of
tests/scenarios/test_documents_not_read.py and tests/scenarios/in/test_documents_that_do_not_fit_in.py. A flag on a
figure, known or not, and what an entry by hand leaves of it; what the flags say; which files a draft names; what an
approver has to name; and that a return does not use a file because a flag cites it. Which files of a GSTR-3B's tables
are flagged is in test_gstr3b.py."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import partial
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_gstr3b import PACK, SALES, line, sales, stored
from test_returns_workflow import ENTRY, KNOWN, LINE, OTHER, RULE_REF
from test_withdrawals import BANK, Firm, _engine, _flag, before_iss_0062, firm  # noqa: F401 - a fixture

from app.api import create_app
from app.config import Settings
from app.models import ReturnDocumentsUsed
from app.reconcile.gstr2b_itc import CREDIT_NOTE, RULINGS
from app.reconcile.register_fit import withdrawing
from app.returns import drafting, gstr3b
from app.returns.content import ConnectorLine, DocumentLine, Figure, Flag, FlagCode
from app.returns.red_flags import document_not_read, documents_do_not_fit, drafted_without_figure
from app.returns.sales_registers import MOST_REGISTERS
from app.task_types import DocType
from app.tenant_data import ClientFacts, DocumentInfo
from app.withdrawals import sources_of

CODING = Flag(
    code=FlagCode.GST_CODING_MISMATCH,
    message="TaxType overrides the account",
    lineage=(ConnectorLine(connector="xero", locator="/BankTransactions/1"),),
)
COMPUTED = Figure.computed(KNOWN, "Supplies", Decimal("5.00"), (RULE_REF,), (LINE,), flags=(CODING,))
UNKNOWN = Figure.unknown(OTHER, "Cess", (RULE_REF,))
SCAN = b"%PDF-1.7 a scan"  # no format that Intake knows


# -- a flag on a figure, known or not --------------------------------------------------------------


@pytest.mark.parametrize("figure", [COMPUTED, UNKNOWN], ids=["known", "unknown"])
def test_a_flag_of_the_draft_stays_whatever_is_entered_or_cleared(figure: Figure) -> None:
    """The flag for the entry by hand comes and goes; the draft's stay, in their order. A cleared figure is again what the
    draft made of it, so the return has the version that it had."""
    added = (documents_do_not_fit("sales_register", ["b", "c"]), document_not_read(["a"]))
    drafted = figure.flagged(*added)
    assert drafted.flags == (*figure.flags, *added)
    assert figure.flagged() == figure == drafted.model_copy(update={"flags": figure.flags})
    by_hand = FlagCode.UNTRACED if figure is UNKNOWN else FlagCode.DIFFERS_FROM_COMPUTATION
    entered = drafted.set_by_hand("12.00", ENTRY)
    again = entered.set_by_hand("13.00", ENTRY)
    for now in (entered, again):
        assert (now.flags[:-1], now.flags[-1].code) == (drafted.flags, by_hand)
    assert entered.cleared() == again.cleared() == drafted
    for stored_figure in (drafted, entered):
        assert Figure.model_validate(stored_figure.model_dump(mode="json")) == stored_figure


# -- what the flags say ----------------------------------------------------------------------------

Raise = Callable[[Sequence[str]], Flag]
DO_NOT_FIT: tuple[DocType, ...] = ("sales_register", "purchase_register", "gstr2b")
EVERY = [
    pytest.param(document_not_read, FlagCode.DOCUMENT_NOT_READ, id="not-read"),
    *(
        pytest.param(partial(documents_do_not_fit, kind), FlagCode.DOCUMENTS_DO_NOT_FIT, id=kind)
        for kind in DO_NOT_FIT
    ),
]


@pytest.mark.parametrize(("flag_of", "code"), EVERY)
def test_a_flag_cites_its_files_and_says_how_many_and_what_to_do(flag_of: Raise, code: FlagCode) -> None:
    for documents in (["file-x"], ["file-y", "file-x"], [f"file-{n}" for n in range(12)]):
        flag = flag_of(documents)
        assert flag.code is code
        assert flag.lineage == tuple(DocumentLine(document_id=d, locator="file") for d in documents)
        assert re.findall(r"(?<![\w.(])\d+(?![\w).])", flag.message)[0] == str(len(documents))
        assert "file-" not in flag.message
        assert "partner or manager" in flag.message and "withdraw" in flag.message
        assert flag.message.endswith("raft again.")


@pytest.mark.parametrize(("flag_of", "code"), EVERY)
def test_a_flag_about_very_many_files_can_be_stored(flag_of: Raise, code: FlagCode) -> None:
    """A message may have 400 characters. One that is longer would fail the draft."""
    assert len(flag_of([str(n) for n in range(99_999)]).lineage) == 99_999


@pytest.mark.parametrize(
    ("kind", "says"),
    [
        ("sales_register", ("2 sales registers", "Table 3.1 was left empty", withdrawing("sale"))),
        ("purchase_register", ("2 purchase registers", "Table 4(A)(5)", withdrawing("purchase"))),
        ("gstr2b", ("2 different GSTR-2Bs for one month", "Table 4(A)(5)", "not the portal's")),
    ],
)
def test_what_is_said_of_files_that_do_not_fit_is_right_for_their_kind(
    kind: DocType, says: tuple[str, ...]
) -> None:
    message = documents_do_not_fit(kind, ["a", "b"]).message
    assert [text for text in says if text not in message] == []


RULE_45 = "in.gst.gstr3b.table_4_a_5"
REASONS = {
    "document.sales_register": "no sales register for the period",
    "document.purchase_register": "no purchase register for the period",
    "document.gstr2b": "no GSTR-2B for the period",
    "client.registration_id": "the client has no GSTIN on record",
    f"{CREDIT_NOTE}29ZZZCS1001A1ZG/SS/CN/0032": "1 supplier's credit note(s) in GSTR-2B are not matched with the purchase "
    "register",
    "ruling.gstr2b_reverse_charge": "reverse charge awaits a CA's ruling",
    "ruling.gstr2b_amendments": "amendments await a CA's ruling",
    "ruling.gstr2b_isd": "ISD credits await a CA's ruling",
    "ruling.gstr2b_imports": "imports of goods await a CA's ruling",
    f"rule.{RULE_45}": "no rule is in effect for the period",
    "rule.au.gst.bas.whole_dollars": "no rule is in effect for the period",
    "rule.au.gst.bas.whole_dollars:negative": "a total is below zero, and no rule covers that",
    f"mapping.{RULE_45}:2026-04-01": "Lodgr cannot compute the rule that is in effect",
    "mapping.au.gst.bas.g1@2026-07-01": "Lodgr cannot compute the rule that is in effect",
    "mapping.sales_register:Credit Note/Taxable": "the sales register has credit or debit notes, which Lodgr does not add up yet",
    "mapping.xero:SPEND/ZZZ Trading": "Xero has entries that no rule covers",
    "profile.xero_organisation": "the client's Xero organisation is not on record",
    "profile.bas_g1_includes_gst": "it is not on record whether G1 includes GST",
    "connector.xero": "Xero gave no answer that Lodgr can read",
    "something.new": "something else is missing",
}


@pytest.mark.parametrize(("entry", "says"), REASONS.items(), ids=list(REASONS))
def test_every_reason_has_words_and_none_is_quoted(entry: str, says: str) -> None:
    flag = drafted_without_figure("Table 4(A)(5)", [entry, entry])  # several rows can have the same one
    assert flag.code is FlagCode.DRAFTED_WITHOUT_FIGURE and flag.lineage == ()
    assert flag.message.startswith(f"Lodgr left figures of Table 4(A)(5) empty: {says}. ")
    assert flag.message.endswith("draft again.") and "ZZZ" not in flag.message


def test_no_ruling_is_without_words_and_reasons_stand_side_by_side_each_once() -> None:
    assert {ruling for ruling, _ in RULINGS.values()} <= REASONS.keys()
    missing = [f"{CREDIT_NOTE}A/1", "rule.a", f"{CREDIT_NOTE}B/1", "rule.b", "ruling.gstr2b_isd"]
    lines = [DocumentLine(document_id="g", locator=f"/nt/{n}") for n in (2, 1)]
    flag = drafted_without_figure("this BAS", missing, [*lines, lines[0]])
    assert (
        "of this BAS empty: 2 supplier's credit note(s) in GSTR-2B are not matched with the purchase register; no rule is in "
        "effect for the period; ISD credits await a CA's ruling. " in flag.message
    )
    assert flag.lineage == tuple(lines)


def test_too_many_registers_are_told_of_with_what_to_do_unless_there_is_another_reason_too() -> None:
    """Both do not fit into 400 characters (ISS-0124)."""
    entry = "limit.sales_registers"
    for count in (61, 99_999):  # several rows have the same entry
        message = drafted_without_figure("Table 3.1", [entry, entry], (), count).message
        assert message.startswith(f"Table 3.1 is empty: {count} sales registers (limit {MOST_REGISTERS}). ")
        assert withdrawing("sale") in message and message.endswith("raft again.")
    message = drafted_without_figure("Table 3.1", ["rule.a", entry], (), 61).message
    assert message.startswith(
        "Lodgr left figures of Table 3.1 empty: no rule is in effect for the period; 61 sales registers (limit "
        f"{MOST_REGISTERS}). An amount entered by hand "
    )


@pytest.mark.parametrize(
    ("what", "missing"),
    [
        ("Table 3.1", ["rule.a", "mapping.a:2026-04-01", "document.sales_register"]),
        ("Table 3.1", ["rule.a", "mapping.a:2026-04-01", "mapping.sales_register:Credit Note/Taxable"]),
        (
            "Table 4(A)(5)",
            ["document.purchase_register", "document.gstr2b", *(r for r, _ in RULINGS.values())],
        ),
        ("Table 4(A)(5)", [*(r for r, _ in RULINGS.values()), *(f"{CREDIT_NOTE}{n}" for n in range(99_999))]),
        ("this BAS", ["rule.a", "mapping.a@b", "profile.bas_g1_includes_gst", "profile.xero_organisation"]),
        ("this BAS", ["profile.bas_g1_includes_gst", "mapping.xero:SPEND/X"]),
        ("this BAS", ["profile.bas_g1_includes_gst", "rule.au.gst.bas.whole_dollars:negative"]),
    ],
)
def test_all_reasons_that_there_can_be_at_once_fit_into_a_message(what: str, missing: list[str]) -> None:
    """One of more than 400 characters would fail the draft."""
    assert "something else" not in drafted_without_figure(what, missing).message


# -- which files a draft names ---------------------------------------------------------------------


@dataclass
class Files:
    """A stand-in for the firm-scoped TenantReader: the uploads, and those whose content a run read."""

    uploads: list[DocumentInfo]
    documents_read: set[str] = field(default_factory=set)

    def documents(self, client_id: str) -> list[DocumentInfo]:
        return list(self.uploads)


def _drafted(settings: Settings, files: Files, compute: drafting.Compute) -> drafting.Draft:
    request = drafting.DraftRequest(
        data=files,  # type: ignore[arg-type]
        settings=settings,
        client=ClientFacts("c1", "in", None, None),
        form="GSTR-3B",
        period_start=date(2026, 9, 1),
        period_end=date(2026, 9, 30),
        pack=PACK,
    )
    return drafting.draft(request, compute)


def _info(document_id: str, doc_type: str | None, content: bytes) -> DocumentInfo:
    return dataclasses.replace(stored(document_id, "unknown", content)[0], doc_type=doc_type)


@pytest.mark.parametrize("first", [COMPUTED, UNKNOWN], ids=["known", "unknown"])
@pytest.mark.parametrize(
    ("uploads", "read", "unread", "named"),
    [
        ([], "", "", ""),
        ([("x", "unknown", b"1")], "", "", "x"),
        ([("x", None, b"1")], "", "", "x"),
        ([("p", "purchase_register", b"1")], "", "", ""),
        ([("p", "purchase_register", b"1")], "p", "p", "p"),
        ([("x", "unknown", b"1"), ("y", "unknown", b"1")], "", "", "x y"),
        ([("x", "unknown", b"1"), ("p", "purchase_register", b"1")], "p", "", ""),
        ([("p", "purchase_register", b"1"), ("x", None, b"1")], "", "", ""),
        ([("x", "unknown", b"1"), ("p", "purchase_register", b"1")], "p", "p", "p"),
        ([("p", "gstr2b", b"1"), ("z", None, b"2"), ("x", "unknown", b"3")], "p", "p", "z x p"),
        ([("p", None, b"1")], "p", "", ""),
        ([("x", "unknown", b"1"), ("p", None, b"1")], "p", "", ""),
        ([("p", None, b"1")], "p", "p", "p"),
    ],
    ids=[
        "no-files",
        "unknown",
        "not-looked-at-yet",
        "recognised",
        "recognised-and-cannot-be-read",
        "one-unknown-file-twice",
        "uploaded-again-and-recognised",
        "recognised-before",
        "uploaded-again-recognised-and-cannot-be-read",
        "several",
        "recognised-and-read-while-the-draft-ran",
        "the-same-and-uploaded-before",
        "recognised-while-the-draft-ran-and-cannot-be-read",
    ],
)
def test_a_draft_flags_the_files_it_has_nothing_of_on_its_first_figure_and_changes_nothing_else(
    settings: Settings,
    uploads: list[tuple[str, str | None, bytes]],
    read: str,
    unread: str,
    named: str,
    first: Figure,
) -> None:
    """``read``: whose content the computation read; ``unread``: those of them that it could not."""
    last = Figure.unknown("3.1(e).state_ut_tax", "State tax", (RULE_REF,))
    made = drafting.FormDraft((first, last), ("6.1",), ("ruling.example",), unread=tuple(unread.split()))
    files = Files([_info(*upload) for upload in uploads])

    def compute(request: drafting.DraftRequest) -> drafting.FormDraft:
        files.documents_read |= set(read.split())
        return made

    result = _drafted(settings, files, compute)
    plain = _drafted(settings, Files([]), lambda _: dataclasses.replace(made, unread=()))
    flags = (document_not_read(named.split()),) if named else ()
    assert result.content.figures == (first.flagged(*flags), last)
    unflagged = result.content.model_copy(update={"figures": (first, last)})
    assert dataclasses.replace(result, content=unflagged) == plain


def test_a_file_that_intake_comes_to_after_the_computation_passed_it_is_still_flagged(
    settings: Settings,
) -> None:
    """Nothing of it is in the draft, though Lodgr knows it by the time the draft is made."""
    files = Files([_info("s", None, SALES)])

    def compute(request: drafting.DraftRequest) -> drafting.FormDraft:
        files.uploads = [_info("s", "sales_register", SALES)]
        return drafting.FormDraft((UNKNOWN,), ("6.1",), ("document.sales_register",))

    (figure,) = _drafted(settings, files, compute).content.figures
    assert figure.flags == (document_not_read(["s"]),)


# -- what an approver has to name ------------------------------------------------------------------

FIRST, SECOND, ITC = "3.1(a).taxable_value", "3.1(a).integrated_tax", "4(A)(5).integrated_tax"


def _flags(shown: dict[str, Any]) -> dict[str, list[str]]:
    """The codes on each flagged figure: an approver names exactly these figures."""
    return {f["field"]: [x["code"] for x in f["flags"]] for f in shown["content"]["figures"] if f["flags"]}


def _set(firm: Firm, amounts: dict[str, str | None]) -> dict[str, Any]:  # noqa: F811
    """Enter ``amounts`` by hand, by field; None clears one."""
    now = firm.ret()
    figures = [
        {"field": name, **({"clear": True} if amount is None else {"amount": amount, "note": "books"})}
        for name, amount in amounts.items()
    ]
    url, body = f"/api/returns/{now['return_id']}", {"version": now["version"], "figures": figures}
    assert firm.api.patch(url, headers=firm.preparer, json=body).status_code == 200
    return firm.ret()


def test_an_approver_names_a_flagged_figure_from_draft_to_draft(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two registers that do not fit, a Total in one of them that is not the sum, a scan, and no purchases at all: a return
    with all four flags. They are there before, while and after amounts are entered by hand, and an approver names each of
    their figures once for all of its flags. Only a new draft, once the files are cleared away, has none for them; what is
    still missing is still told."""
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), gstr3b.compute)
    firm.upload(SALES)
    other = firm.upload(sales(line("Taxable", "1.00").removesuffix("1.00") + "9.00"))
    scan = firm.upload(SCAN)
    firm.draft()
    drafted = firm.ret()
    of_files = ["documents_do_not_fit", "total_is_not_the_sum", "document_not_read"]
    empty = ["drafted_without_figure"]
    assert _flags(drafted) == {FIRST: of_files, ITC: empty}
    entered = _set(firm, {SECOND: "1.00"})
    assert _flags(entered) == {FIRST: of_files, SECOND: ["untraced"], ITC: empty}
    entered = _set(firm, {FIRST: "2.00", ITC: "4.00"})
    both = {FIRST: [*of_files, "untraced"], ITC: [*empty, "untraced"]}
    assert _flags(entered) == both | {SECOND: ["untraced"]}
    assert _flags(_set(firm, {SECOND: None})) == both
    cleared = _set(firm, {FIRST: None, ITC: None})
    assert (cleared["version"], _flags(cleared)) == (drafted["version"], {FIRST: of_files, ITC: empty})

    unknown = [f["field"] for f in drafted["content"]["figures"] if f["status"] == "unknown"]
    entered = _set(firm, dict.fromkeys(unknown, "3.00"))
    assert _flags(entered) == {name: ["untraced"] for name in unknown} | both
    firm.take_to("in_review")
    without = [[f for f in unknown if f != flagged] for flagged in (FIRST, ITC)]
    for named in ([], [FIRST, ITC], *without, [*unknown, FIRST]):
        firm.step("approve", firm.manager, 409, acknowledged_flags=named)
    firm.step("approve", firm.manager, 201, acknowledged_flags=unknown)

    firm.step("reopen", firm.preparer, 200, reason="files cleared away")
    assert [firm.withdraw(document).status_code for document in (other, scan)] == [200, 200]
    assert _flags(firm.ret()) == _flags(entered)  # a version never changes
    assert _flags(_set(firm, dict.fromkeys(unknown))) == {FIRST: of_files, ITC: empty}
    firm.draft()
    assert _flags(firm.ret()) == {ITC: empty}


# -- a file is not used because a flag cites it ----------------------------------------------------


class CitingForm:
    """A GSTR-3B with a figure from a line of ``cited``, and one that is unknown if ``reason`` cannot be read."""

    def __init__(self) -> None:
        self.cited = self.reason = ""

    def __call__(self, request: drafting.DraftRequest) -> drafting.FormDraft:
        cited = DocumentLine(document_id=self.cited, locator="line:2")
        known = Figure.computed(KNOWN, "Supplies", Decimal("5.00"), (RULE_REF,), (cited,))
        reasons = (self.reason,) if self.reason else ()
        zero = Figure.computed(OTHER, "Cess", Decimal("0.00"), (RULE_REF,), ())
        return drafting.FormDraft(
            (known, UNKNOWN if reasons else zero),
            ("6.1",),
            tuple(f"document:{reason}" for reason in reasons),
            tuple(sorted({self.cited, *reasons})),
            {KNOWN: (self.cited,), OTHER: reasons},
            unread=reasons,
        )


@pytest.fixture
def citing(firm: Firm, monkeypatch: pytest.MonkeyPatch) -> CitingForm:  # noqa: F811
    form = CitingForm()
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), form)
    return form


@pytest.mark.parametrize("recorded", [True, False], ids=["recorded", "not-recorded"])
def test_a_file_that_only_a_flag_cites_can_be_withdrawn_and_one_that_a_figure_cites_too_is_used(
    firm: Firm,  # noqa: F811
    citing: CitingForm,
    recorded: bool,
) -> None:
    """Not recorded: what a result used is read from its content, as for one from before ISS-0062."""
    citing.cited, scan = firm.upload(SCAN), firm.upload(SCAN + b" of another page")
    task = firm.draft()
    (flag,) = firm.ret()["content"]["figures"][0]["flags"]
    assert [x["document_id"] for x in flag["lineage"]] == [citing.cited, scan]
    firm.export()
    with firm.factory() as s:  # of the version, and of its export
        assert [row.document_ids for row in s.scalars(select(ReturnDocumentsUsed))] == [[citing.cited]] * 2
    if not recorded:
        before_iss_0062(_engine(firm.factory))
    with TestClient(create_app(firm.settings)) as firm.api:
        for withdrawn, flagged in ((scan, []), (citing.cited, [citing.cited])):
            assert firm.withdraw(withdrawn).status_code == 200
            shown = firm.ret()
            for result in (shown, shown["exports"][0], firm.task(task["id"])):
                assert _flag(result) == (flagged, recorded)


def test_a_file_that_made_a_figure_unknown_counts_until_it_is_entered_though_the_flag_stays(
    firm: Firm,  # noqa: F811
    citing: CitingForm,
) -> None:
    citing.cited, citing.reason = firm.upload(), firm.upload(BANK.replace(b"FEE", b"CHARGE"))
    firm.draft()
    assert firm.withdraw(citing.reason).status_code == 200
    assert _flag(firm.ret()) == ([citing.reason], True)
    entered = firm.edit(other="1.00")
    assert _flag(entered) == ([], True)
    assert _flags(entered) == {KNOWN: ["document_not_read"], OTHER: ["untraced"]}
    assert _flag(firm.edit(other=None)) == ([citing.reason], True)


def test_the_sources_of_a_return_are_what_its_figures_cite(settings: Settings) -> None:
    """Of an edited figure too; the person who entered it is no document."""
    flagged = COMPUTED.flagged(document_not_read(["a"])).set_by_hand("1.00", ENTRY)
    unknown = UNKNOWN.flagged(documents_do_not_fit("gstr2b", ["b", "c"]))
    content = {"figures": [figure.model_dump(mode="json") for figure in (flagged, unknown)]}
    assert sources_of(content) == {LINE.document_id}
    assert sources_of({"figures": []}) == set()
