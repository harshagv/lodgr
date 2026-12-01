# Golden dataset: in-reco-2026q2

checked_by: null
checked_on: null

Status: **awaiting sign-off by a practising CA.** Team 1 built the documents and worked out every
expected figure by hand on 2026-12-01 (arithmetic below). Until a named CA with membership number
sets `checked_by` and `checked_on`, treat every expected figure and category as unverified.

## What it models

One synthetic CA firm (`firm-reco-in`) and one client, **ZZZ Narmada Hardware Supplies**
(`in-reco-narmada`, Karnataka partnership firm, GSTIN `29ZZZFN4321K1ZH`, PAN prefix `ZZZ`), for
Q2 of FY 2026-27 (July-September 2026):

1. **Bank reconciliation** (`reconcile.requested` kind `bank`, 2026-07-01..2026-09-30): three monthly
   bank statements (CSV) against the bank ledger in a Tally Day Book export (XML).
2. **GSTR-2B vs purchase register ITC match** (kind `gstr2b_itc`, 2026-09-01..2026-09-30): the
   September 2026 purchase register (CSV) against the September 2026 GSTR-2B (JSON).
3. **Tally sync**: `sim/tally.json` serves the same Tally export through the simulator
   (`GET /tally/companies/narmada-hardware/ledgers` -> `{"export_xml": ...}`).

All identifiers are synthetic: GSTINs use the `ZZZ` PAN prefix with a valid GSTN check character;
no PAN, Aadhaar or bank account number appears in the documents (the canary tests add fake ones to
copies). Party names are invented. Interfaces: `tests/m2_support.py`.

`clients.json`: the firm, the client and its profile (`tally_bank_ledger` names the Tally ledger
that is the bank account).

## Formats and the sources they follow

| File | Format | Source |
|---|---|---|
| `documents/bank_2026-0{7,8,9}.csv` | Net-banking statement CSV: `Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance`, dates DD/MM/YYYY | Lodgr's chosen layout (modelled on common Indian bank exports; banks publish no standard). Bank parsers per bank come later |
| `documents/tally_daybook_2026q2.xml` | Tally XML: `ENVELOPE/HEADER (VERSION 1, TALLYREQUEST Import, TYPE Data, ID Vouchers)/BODY/DESC/DATA/TALLYMESSAGE/VOUCHER`, `DATE` as YYYYMMDD, `VOUCHERTYPENAME`, `VOUCHERNUMBER`, `PARTYLEDGERNAME`, `NARRATION`, ledger lines with `LEDGERNAME`, `ISDEEMEDPOSITIVE`, `AMOUNT` | https://help.tallysolutions.com/sample-xml/ ("Sales Transaction – As Voucher": the party ledger is `ISDEEMEDPOSITIVE Yes` with a negative `AMOUNT`, the other side `No` with a positive one; `DATE` 20160401). Export of transactions: https://help.tallysolutions.com/tally-prime/data-management/export-data-in-tally/ |
| `documents/purchase_register_2026-09.csv` | Lodgr's purchase register layout: `Supplier GSTIN,...,Taxable Value,IGST,CGST,SGST,Cess,Total`; Document Type `Invoice` or `Credit Note`, values positive | Lodgr's chosen layout (the books side; no statutory format) |
| `documents/gstr2b_092026.json` | GSTR-2B JSON as downloaded from the GST portal: `data.{gstin, rtnprd, version, gendt, docdata.{b2b[].inv[], cdnr[].nt[]}}`; supplier `ctin`, `trdnm`, `supfildt`, `supprd`; document `inum`/`ntnum`, `dt` (DD-MM-YYYY), `val`, `pos`, `rev`, `itcavl`, `txval`, `igst`, `cgst`, `sgst`, `cess` | Tables and JSON download: https://tutorial.gst.gov.in/userguide/returns/Manual_gstr2b.htm and https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm. **Field names not verified against an official schema**: GSTN's API specification (developer.gst.gov.in) did not render as an HTML page Team 1 could read, so the field names follow the portal download as Team 1 knows it. A CA should compare it with a real GSTR-2B download. `itcsumm` (the portal's summary) is deliberately omitted so the match must be computed from documents |

Lineage locators: `line:<n>` (CSV, header = line 1), `voucher:<n>` (n-th `VOUCHER` in the XML),
RFC 6901 JSON Pointers into the GSTR-2B.

## 1. Bank reconciliation (`expected/bank_reco.json`)

Signed amounts: + into the bank, - out. Tally bank-ledger line: signed = -AMOUNT.

| # | Book (Tally voucher) | Bank line | Result |
|---|---|---|---|
| v1 | 25 Jun Payment 9,999.00 | - | outside the period: ignored |
| v2 | 3 Jul Receipt 1,18,000.00 | Jul line 2 | matched |
| v3 | 7 Jul Payment chq 000101 45,000.00 | Jul line 3 | matched |
| v4 | 15 Jul Payment rent 30,000.00 | Jul line 4 | matched |
| v5 | 28 Jul Payment chq 000102 22,420.50 | Jul line 5, 31 Jul | **timing_difference** (cleared 3 days later) |
| v6 | 31 Jul Journal depreciation 12,500.00 | - | does not touch the bank: ignored |
| - | - | Jul line 6, 31 Jul charges 590.00 | **missing_in_books** -590.00 |
| v7 | 5 Aug Receipt 2,36,000.00 | Aug line 2 | matched |
| v8 | 10 Aug Payment Cauvery Electricals 25,000.00 | Aug line 3 | matched |
| v9 | 10 Aug the same payment entered again | - | **duplicate** -25,000.00 |
| v10 | 18 Aug Payment electricity 8,765.43 | Aug line 4 | matched |
| v11 | 24 Aug Receipt Sharavathi 54,000.00 | Aug line 5, 45,000.00 | **amount_mismatch** bank - book = -9,000.00 |
| v12 | 2 Sep Payment salaries 1,50,000.00 | Sep line 2 | matched |
| - | - | Sep line 3, 12 Sep NEFT from Hemavathi Stores 35,400.00 | **missing_in_books** +35,400.00 |
| v13 | 20 Sep Payment 67,890.12 | Sep line 4 | matched |
| v14 | 29 Sep Payment chq 000103 18,000.00 | - (not presented by 30 Sep) | **missing_in_bank** -18,000.00 |

Totals:

- Bank opening 5,00,000.00 (first line's balance 6,18,000.00 less its deposit 1,18,000.00); closing
  5,84,733.95 (last line of the September statement).
- Bank net = 1,18,000 - 45,000 - 30,000 - 22,420.50 - 590 + 2,36,000 - 25,000 - 8,765.43 + 45,000
  - 1,50,000 + 35,400 - 67,890.12 = **84,733.95** (= 5,84,733.95 - 5,00,000.00).
- Books net (v2-v5, v7-v14) = 1,18,000 - 45,000 - 30,000 - 22,420.50 + 2,36,000 - 25,000 - 25,000
  - 8,765.43 + 54,000 - 1,50,000 - 67,890.12 - 18,000 = **15,923.95**.
- Explained: 15,923.95 - (-18,000.00 missing in bank) - (-25,000.00 duplicate) + (-590.00 +
  35,400.00 missing in books) + (-9,000.00 amount mismatch) = 84,733.95; unexplained **0.00**.
  The timing difference nets to zero inside the period (-22,420.50).
- Eight exact matches; 12 bank lines and 12 in-period bank vouchers, each used once.

## 2. ITC match, September 2026 (`expected/gstr2b_itc.json`)

ITC = IGST + CGST + SGST + cess. Only figures on which the register and GSTR-2B agree exactly are
eligible (CGST Rules rule 36(4)(b): no ITC unless communicated in FORM GSTR-2B,
https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html);
credit notes in GSTR-2B reduce the credit (GSTR-2B FAQ: credit notes are in Part B and the credit
is reversed in GSTR-3B Table 4(A)(5), https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm).

| Document | Register (line) | GSTR-2B (pointer) | Result | ITC |
|---|---|---|---|---|
| SS/26-27/0451, ZZZ Steel Traders 29ZZZCS1001A1ZG | taxable 1,00,000.00, CGST 9,000.00, SGST 9,000.00 (2) | same (`/data/docdata/b2b/0/inv/0`) | matched | 18,000.00 |
| MT-7781, ZZZ Machine Tools 27ZZZCM2002B1ZL | 2,50,000.00, IGST 45,000.00 (3) | same (`b2b/1/inv/0`) | matched | 45,000.00 |
| KP/0915, ZZZ Kanchi Packaging 33ZZZFK3003C1ZJ | 12,345.60, IGST 2,222.21 (4) | 13,245.60, IGST 2,384.21 (`b2b/2/inv/0`) | **amount_mismatch** | 2B - books = 162.00, on hold |
| YD/26/3344, ZZZ Yamuna Digital 07ZZZCD6006F1ZC | 7,777.77, IGST 1,400.00 (5) | same (`b2b/5/inv/0`) | matched | 1,400.00 |
| SS/CN/0032 credit note, ZZZ Steel Traders | 10,000.00, CGST 900.00, SGST 900.00 (6) | same (`/data/docdata/cdnr/0/nt/0`) | matched credit note | **-1,800.00** |
| MT-7802, ZZZ Machine Tools | booked under 27ZZZCM2002B1ZL, 60,000.00, IGST 10,800.00 (7) | issued from 29ZZZCM2002B1ZH, CGST 5,400.00 + SGST 5,400.00 (`b2b/4/inv/0`) | **gstin_mismatch** | 10,800.00 on hold |
| HF-2026-118, ZZZ Hosur Fasteners 29ZZZCH4004D1ZC | 40,000.00, CGST 3,600.00, SGST 3,600.00 (8) | absent | **missing_in_gstr2b** | 7,200.00 on hold |
| VL/889, ZZZ Vrishabhavathi Logistics 29ZZZPV5005E1Z2 | absent | 8,000.00, CGST 720.00, SGST 720.00 (`b2b/3/inv/0`) | **missing_in_register** | 1,440.00 |

Totals (IGST / CGST / SGST / cess / total):

- Register ITC (invoices less the credit note): 59,422.21 / 11,700.00 / 11,700.00 / 0.00 / **82,822.21**.
- GSTR-2B ITC (all `itcavl` "Y", less the credit note): 48,784.21 / 14,220.00 / 14,220.00 / 0.00 / **77,224.21**.
- Eligible ITC = 18,000 + 45,000 + 1,400 - 1,800: 46,400.00 / 8,100.00 / 8,100.00 / 0.00 / **62,600.00**.
- On hold = register - eligible: 13,022.21 / 3,600.00 / 3,600.00 / 0.00 / **20,222.21**
  (KP/0915 2,222.21 + MT-7802 10,800.00 + HF-2026-118 7,200.00).

Judgement a CA must confirm: amount and GSTIN mismatches are held in full rather than claimed at
the lower figure. Lodgr reports both sides and never chooses one; whether the preparer then
claims the lower figure is their call.

## Expected outputs

- `expected/classification.json`: doc_type and format Intake must give each document.
- `expected/bank_reco.json`, `expected/gstr2b_itc.json`: matched pairs, the exact mismatch list
  (lineage as `{file, locator}`; tests swap in the uploaded document ids) and totals. Money is an
  exact two-decimal string.
