"""What a connector sends as an id or as a word (ISS-0128; Team 1, 2027-01-02).

Xero and the two registers are other people's systems. What they answer is text, and a few of these texts go into a result as they
came. An identifier in one of them would be readable there, and CLAUDE.md, "Data protection", has identifiers masked.

Sources: CLAUDE.md, "Data protection" and non-negotiables 4 and 5.
- Xero's own definition of its APIs, https://github.com/XeroAPI/Xero-OpenAPI: ``BankTransactionID`` (Accounting API) and
  ``statementLineId`` (Finance API) are made by Xero and have the format uuid; ``TaxType`` and ``AccountCode`` are text. Every tax type
  that Xero's libraries list, and TAX001 and so on for a rate that a client made, is capital letters and digits.
- Xero Central, "Import a chart of accounts", https://central.xero.com/s/article/Import-a-chart-of-accounts: the client chooses the
  code of an account, up to 10 letters, numbers or symbols. 09-BANK is one in Xero's definition.
- GST portal, "Search Taxpayer", https://tutorial.gst.gov.in/userguide/taxpayersdashboard/Search_Taxpayer_manual.htm: a registration is
  Active, Suspended or Cancelled. The manual has no list of all words that the portal may show.
- ABN Lookup, https://abr.business.gov.au/Help/Glossary: an ABN is active or cancelled.

The rule:

1. **An id of Xero** leads a person from a figure to the entry behind it. It stands in the lineage as it came and is never masked, as a
   masked one leads nowhere. So Lodgr takes only what can be one, in every transaction and feed line that it reads:

   - ``BankTransactionID``: a GUID, which is hexadecimal digits in groups of 8, 4, 4, 4 and 12, and nothing before or after them;
   - ``StatementLineID``: a GUID too, or ``sl-`` and four digits, as Lodgr's simulator writes it. Xero's Accounting API has no feed, so
     its lines come from the simulator only until the connector is verified.

   With anything else there the answer is none of Xero's: ``unknown`` with ``connector.xero``, as for any answer that cannot be read.
   Nothing of what came is repeated.
2. **A word of Xero** (``TaxType``, ``AccountCode``, ``Type``, ``LineAmountTypes``, ``CurrencyCode``) is not refused. A code that Lodgr
   does not know has to be named, so that a person can look it up; and the shape of a word proves nothing, as a PAN has that of a tax
   type and of an account code. But an identifier in it is masked wherever a result says the word: in ``missing``, as it is today
   (ISS-0094), and in ``account_code``, ``account_tax_type``, ``line_tax_type`` and ``suggested_fix`` of a reconciliation. The
   rest of the word stays, and a word without an identifier stays as it came. What is compared is the word as it came.
3. **The status of a registration** is one of the register's own words: Active, Cancelled or Suspended for a GSTIN, Active or Cancelled
   for an ABN. ``registration_status`` of the Health Check says that word. With anything else there (another word, a longer text, a list)
   ``status`` is ``unknown``, as it is today, ``registration_status`` is null, and ``detail`` says that the register gave a status which
   Lodgr does not know. What came is not repeated. Whoever connects the real lookup reads its words from the portal first.

No figure changes.

NOT COVERED: digits of a GUID that happen to be somebody's number; ``AccountID``, which no result says; whether the identifiers that
belong into ``data`` (a GSTIN in the Health Check) may stand there as they are, which is for the user to decide
(tests/canaries/test_document_pii.py).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden, load_json
from tests.m2_support import document_bytes, reconcile, require_list, result_data
from tests.m3_support import (
    AU_DATASET,
    PEOPLE_AU,
    Firm,
    figures,
    get_return,
    request_draft,
    return_id_of,
    seed_firm,
    upload_as,
)

RECO = "au-reco-2026q1"
REGISTERS = "health-check-2026"
QUARTER = ("2026-07-01", "2026-09-30")
PAN = "ZZZPK1234Q"  # synthetic, as in tests/canaries/test_document_pii.py
TFN = "876 543 210"
RAW = (PAN, TFN, TFN.replace(" ", ""))

Change = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class Practice:
    """A firm whose client can be pointed at each of several organisations in Xero."""

    h: Harness
    firm: Firm
    profile: dict[str, Any]

    def _point_at(self, organisation: str) -> None:
        r = self.h.api.put(
            f"/api/clients/{self.firm.client_id}/profile",
            headers=self.firm.partner.auth,
            json={"profile": {**self.profile, "xero_organisation": organisation}},
        )
        assert r.status_code == 200, r.text[:300]

    def bas(self, organisation: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """The task that drafts the BAS, and the return."""
        self._point_at(organisation)
        task = request_draft(self.h, self.firm.preparer, self.firm, "BAS", *QUARTER)
        return task, get_return(self.h, self.firm.preparer, return_id_of(task))

    def reconciled(self, organisation: str) -> dict[str, Any]:
        self._point_at(organisation)
        return reconcile(self.h, self.firm.tenant_id, self.firm.client_id, "ledger_vs_feed", *QUARTER)


Practices = Callable[[str, dict[str, Change]], Practice]


@pytest.fixture
def practices(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> Practices:
    """A practice for a dataset and some changes: Xero has the golden organisation once for each, under the change's name."""

    def practice(dataset_id: str, changes: dict[str, Change]) -> Practice:
        organisations = {}
        for name, change in changes.items():
            organisations[name] = load_json(golden(dataset_id) / "sim" / "xero.json")["karri-joinery"]
            change(organisations[name])
        (tmp_path / "xero.json").write_text(json.dumps(organisations), encoding="utf-8")
        h = harness_factory(LODGR_SIM_URL=start_simulator(tmp_path))
        firm = seed_firm(h, AU_DATASET, PEOPLE_AU)
        statement = "bank_statement_2026q1.csv"
        upload_as(h, firm.preparer, firm.client_id, statement, document_bytes(RECO, statement))
        h.drain()
        profile = load_json(golden(AU_DATASET) / "clients.json")["clients"][0]["profile"]
        return Practice(h, firm, profile)

    return practice


def _shows_nothing_of(text: str, *results: dict[str, Any]) -> bool:
    shown = json.dumps(results, ensure_ascii=False)
    return not any(raw in shown for raw in (text, *RAW))


def test_an_id_that_xero_cannot_have_made_is_no_source(practices: Practices) -> None:
    """Golden: au-bas-2026q1, one id of Xero's answer changed at a time; the statement of au-reco-2026q1. Rule 1. The BAS and the
    reconciliation are unknown, with ``connector.xero`` and no figure, and nothing of the id is in them. A short id is refused like one
    that holds an identifier: it leads nowhere in Xero. With ids that Xero makes, for the feed line too, both are as before."""
    feed_id = "f0000000-0000-4000-8000-000000000001"

    def transaction(text: str) -> Change:
        return lambda xero: xero["BankTransactions"][2].update(BankTransactionID=text)

    def feed_line(text: str) -> Change:
        return lambda xero: xero["StatementLines"][0].update(StatementLineID=text)

    golden_id = "b7000000-0000-4000-8000-000000000003"
    sent = {
        **{text: transaction(text) for text in ("bt-0003", PAN, f"TFN {TFN}", f"{golden_id} TFN {TFN}")},
        **{text: feed_line(text) for text in (f"sl-{RAW[2]}", f"{feed_id} {PAN}")},
    }
    names = {text: f"changed-{i}" for i, text in enumerate(sent)}
    changes = {names[text]: change for text, change in sent.items()}
    practice = practices(AU_DATASET, {"right": feed_line(feed_id), **changes})
    wrong = {}
    for text, name in names.items():
        reconciliation, (bas, ret) = practice.reconciled(name), practice.bas(name)
        for task in (reconciliation, bas):
            says = (task["outcome"], (task["result"] or {}).get("missing"))
            if says != ("unknown", ["connector.xero"]) or not _shows_nothing_of(text, task):
                wrong[f"{task['task_type']}: {text}"] = (*says, task["summary"])
        if {f["amount"] for f in figures(ret).values()} != {None} or not _shows_nothing_of(text, ret):
            wrong[f"return: {text}"] = figures(ret)
    assert wrong == {}

    task, ret = practice.bas("right")
    assert (task["outcome"], ret["missing"]) == ("ok", [])
    assert f'"StatementLines/{feed_id}"' in json.dumps(result_data(practice.reconciled("right")))


def test_an_identifier_in_a_word_of_xero_is_masked_in_a_reconciliation(practices: Practices) -> None:
    """Golden: au-reco-2026q1 with these words of Xero changed. Rule 2. By the golden chart of accounts:
    #1 is coded 09-BANK, TAX001: no such account, GST 500.00 unchecked, both words as they came;
    #2 has a PAN as its account: no such account, GST 120.00 unchecked;
    #3 has a TFN in its tax type, and the default of 461 is INPUT: 20.00;
    #4 is the golden mismatch, 2.00;
    #7 is coded INPUT, and the default of 445 is a PAN: 90.00.
    The reconciliation is made and names each line. Where the identifier was, a masked text stands, also in ``suggested_fix``."""

    def words(xero: dict[str, Any]) -> None:
        first, second, third = (t["LineItems"][0] for t in xero["BankTransactions"][:3])
        first.update(AccountCode="09-BANK", TaxType="TAX001")
        second.update(AccountCode=PAN)
        third.update(TaxType=f"TFN {TFN}")
        next(a for a in xero["Accounts"] if a["Code"] == "445").update(TaxType=PAN)

    task = practices(RECO, {"words": words}).reconciled("words")
    assert task["outcome"] == "ok", task["summary"]
    found: dict[int, dict[str, Any]] = {}
    for m in require_list(result_data(task), "mismatches", task):
        if m["category"].startswith("gst_coding"):
            number = int(m["lineage"][0]["locator"].removesuffix("/LineItems/0")[-2:])
            keys = ("category", "amount", "account_code", "account_tax_type", "line_tax_type")
            found[number] = {k: m.get(k, "<absent>") for k in keys}
            assert m["suggested_fix"].strip()
    where = {2: "account_code", 3: "line_tax_type", 7: "account_tax_type"}
    masked = {number: found[number].pop(key) for number, key in where.items()}
    unchecked, mismatch = "gst_coding_unchecked", "gst_coding_mismatch"
    assert {n: tuple(f.values()) for n, f in found.items()} == {
        1: (unchecked, "500.00", "09-BANK", None, "TAX001"),
        2: (unchecked, "120.00", None, "INPUT"),
        3: (mismatch, "20.00", "461", "INPUT"),
        4: (mismatch, "2.00", "404", "INPUTTAXED", "INPUT"),
        7: (mismatch, "90.00", "445", "INPUT"),
    }
    assert all(isinstance(text, str) and text.strip() for text in masked.values()), masked
    assert masked[3].startswith("TFN "), masked
    assert _shows_nothing_of(PAN, task), masked


def test_a_status_that_no_register_has_is_not_repeated(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: health-check-2026, the status of four GSTINs and two ABNs changed. Rule 3. Each of them is unknown, without a word of the
    register, and ``detail`` says why. Suspended is a word of the GST portal and none of ABN Lookup. What came is nowhere in the
    answer, 200,000 letters neither. The others keep their word."""
    sent: dict[str, Any] = {
        "29ZZZCH2101A1ZO": PAN,
        "07ZZZFH2102B1ZL": f"Active TFN {TFN}",
        "24ZZZCH2106F1ZJ": ["Active", PAN],
        "27ZZZCH2108H1Z7": "x" * 200_000,
        "19900000021": f"TFN {TFN}",
        "89900000022": "Suspended",
    }
    for name, key in (("gst_taxpayers.json", "status"), ("abn_records.json", "abn_status")):
        records = load_json(golden(REGISTERS) / "sim" / name)
        for number in records.keys() & sent.keys():
            records[number][key] = sent[number]
        (tmp_path / name).write_text(json.dumps(records), encoding="utf-8")
    h = harness_factory(LODGR_SIM_URL=start_simulator(tmp_path))
    h.seed_tenant("firm-hc", "Synthetic firm (golden health-check-2026)")

    unknown = ("unknown", None)
    want = {
        "in": {
            **dict.fromkeys(list(sent)[:4], unknown),
            "29ZZZPH2103C1ZR": ("inactive", "Cancelled"),
            "27ZZZCH2104D1ZJ": ("inactive", "Suspended"),
        },
        "au": {**dict.fromkeys(list(sent)[4:], unknown), "70900000023": ("inactive", "Cancelled")},
    }
    for jurisdiction, expected in want.items():
        payload = {"jurisdiction": jurisdiction, "identifiers": list(expected)}
        task = h.run_task("firm-hc", "health_check.requested", payload)
        results = require_list(result_data(task), "results", task)
        said = {r["identifier"]: (r["status"], r.get("registration_status", "<absent>")) for r in results}
        assert {n: (s, w if w is None else str(w)[:40]) for n, (s, w) in said.items()} == expected
        assert all(r.get("detail") for r in results if r["status"] == "unknown"), results
        assert _shows_nothing_of("x" * 50, task)
