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
   (`GET /tally/companies/narmada-hardware/ledgers` -> `{"export_xml": ...}`), and under
   `narmada-hardware-as-tally-answers` the same vouchers in the form in which Tally itself answers (section 6).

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
| `documents/tally_daybook_2026q2_reserved_words.xml`, `..._utf16.xml` | The same vouchers with the words that Tally reserves, in UTF-8 and in UTF-16 with its byte order mark (section 6) | https://help.tallysolutions.com/xml-integration/ ("Basic Template": `HEADER/TALLYREQUEST` "Import Data", `BODY/IMPORTDATA/REQUESTDESC` and `REQUESTDATA/TALLYMESSAGE`); encodings: https://help.tallysolutions.com/pre-requisites-for-integrations/. That Tally writes `&#4;` before these words is not in its help: section 6 |
| `documents/purchase_register_2026-09.csv` | Lodgr's purchase register layout: `Supplier GSTIN,...,Taxable Value,IGST,CGST,SGST,Cess,Total`; Document Type `Invoice`, `Credit Note` or `Debit Note` (ISS-0013), values positive | Lodgr's chosen layout (the books side; no statutory format) |
| `documents/gstr2b_092026.json` | GSTR-2B JSON as downloaded from the GST portal: `data.{gstin, rtnprd, version, gendt, docdata.{b2b[].inv[], cdnr[].nt[]}}`; supplier `ctin`, `trdnm`, `supfildt`, `supprd`; document `inum`/`ntnum`, `dt` (DD-MM-YYYY), `val`, `pos`, `rev`, `itcavl`, `txval`, `igst`, `cgst`, `sgst`, `cess` | Tables and JSON download: https://tutorial.gst.gov.in/userguide/returns/Manual_gstr2b.htm and https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm. **Field names not verified against an official schema**: GSTN's API specification (developer.gst.gov.in) did not render as an HTML page Team 1 could read, so the field names follow the portal download as Team 1 knows it. A CA should compare it with a real GSTR-2B download. `itcsumm` (the portal's summary) is deliberately omitted so the match must be computed from documents |

Lineage locators: `line:<n>` (CSV, header = line 1), `voucher:<n>` (n-th `VOUCHER` in the XML),
RFC 6901 JSON Pointers into the GSTR-2B.

## How much a JSON file can hold (ISS-0159, added 2027-01-02)

The rule is in `tests/m2_support.py` item 4, the cases in `tests/scenarios/in/test_intake_in.py`. The limits are 1,000,000 lists and objects (`[` and `{`),
3,000,000 commas and 1,000 different names of keys. Counted with a script of Team 1's own, not with Lodgr, in the files as they stand here,
then written on one line without spaces, as a portal may send them, and for 25 MB (26,214,400 bytes), the most that an upload may have:

| File | Bytes on one line | Lists and objects | Commas | Names | In 25 MB: lists and objects | In 25 MB: commas |
|---|---|---|---|---|---|---|
| `documents/gstr2b_092026.json` | 2,400 | 26 | 152 | 34 | 283,989 | 1,660,245 |
| `documents/gstr2b_092026_debit_note.json` | 2,622 | 27 | 170 | 34 | 269,942 | 1,699,636 |
| `documents/gstr2b_092026_impgsez.json` | 2,628 | 30 | 163 | 42 | 299,251 | 1,625,931 |
| `au-reco-2026q1`, `documents/xero_bank_transactions.json` | 5,300 | 42 | 191 | 27 | 207,736 | 944,707 |

The densest that could be made with these names have short invoice numbers, no amount of more than one digit and 50 rate lines (`items`) in each invoice:
412,581 lists and objects and 2,871,495 commas with all four taxes, 697,499 and 2,843,033 with IGST alone. A long supplier name makes a file less dense, also
with five commas in it. **Not verified:** how dense a real download is, and whether the portal still writes rate lines.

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

## 2a. A supplier's credit note that is not matched (ISS-0104, added 2026-12-31, awaiting CA sign-off)

Built in the tests (`tests/scenarios/in/test_unmatched_credit_note_in.py`) from the September register and GSTR-2B
above by changing what is said here and nothing else. The user's decision of 2026-12-31, until a CA has ruled: Table
4(A)(5) has "No figure, with reason". So the match is **unknown** and `missing` has
`match.gstr2b_credit_note:29ZZZCS1001A1ZG/SS/CN/0032`. The totals below are those of what is matched, not the
period's: eligible is 18,000 + 45,000 + 1,400 = 46,400.00 / 9,000.00 / 9,000.00 / 0.00 / **64,400.00** each time, which
is the 62,600.00 of section 2 without the 1,800.00 of the note. GSTR-2B ITC stays **77,224.21**. Totals are IGST / CGST /
SGST / cess / total.

| SS/CN/0032 in the books | Entry | Register ITC | On hold (register - 64,400.00) |
|---|---|---|---|
| not booked | missing_in_register, -1,800.00 | 59,422.21 / 12,600.00 / 12,600.00 / 0.00 / **84,622.21** (82,822.21 + 1,800.00) | 13,022.21 / 3,600.00 / 3,600.00 / 0.00 / **20,222.21** |
| taxable 5,000.00, CGST 450.00, SGST 450.00 | amount_mismatch, -1,800.00 - (-900.00) = -900.00 | 59,422.21 / 12,150.00 / 12,150.00 / 0.00 / **83,722.21** (84,622.21 - 900.00) | 13,022.21 / 3,150.00 / 3,150.00 / 0.00 / **19,322.21** |
| under 29ZZZCM2002B1ZH | gstin_mismatch, -1,800.00 | as section 2: **82,822.21** | 13,022.21 / 2,700.00 / 2,700.00 / 0.00 / **18,422.21** |
| dated 2 October | missing_in_register, -1,800.00 | as not booked | as not booked |
| as GSTR-2B has it, but dated 28 August in both | missing_in_register, -1,800.00: a row of August is not compared in September | as not booked | as not booked |

Two notes with one number: GSTR-2B of 3c with a second credit note SS/CN/0032, of 27ZZZCM2002B1ZL, which the books have as
ss/cn/0032 at half the amount, and the first one not booked. `missing` names both with their suppliers, and
`ruling.gstr2b_reverse_charge`.

No doubt, so a figure as before: the debit note of 3a in GSTR-2B only, and a credit note MT/CN/0009 of 1,000.00 without
tax in GSTR-2B only (both: eligible **62,600.00**); a credit note that only the books have, and one with `itcavl` "N" that
is not booked (both ISS-0020: a figure, but none is given here, as no CA has ruled on it).

For a CA to rule: whether the note reduces 4(A)(5) all the same; whose values count when the books have others; and what
holds if the credit of its invoice was not taken (questions 1 to 3 in ISS-0104).

## 3. ITC match variants for ISS-0013 (added 2026-12-07, awaiting CA sign-off)

Each variant is the September register and/or statement above with one change, so each test
isolates one document kind. Generated from the base files; every other byte is unchanged. The
JSON field names of the added sections (`b2ba`/`cdnra` with `oinum`/`oidt`/`onttyp`/`ontnum`/
`ontdt`, `isd[].doclist[]` with `doctyp`/`docnum`/`docdt`/`itcelg`, `impg[]` and
`impgsez[].boe[]` with `refdt`/`portcode`/`boenum`/`boedt`/`isamd`/`recdt`) follow the GSTR-2B
download as Team 1 knows it and are **not verified against an official GSTN schema** (as above).

| Variant | Files | Change | Expected |
|---|---|---|---|
| 3a debit note | `purchase_register_2026-09_debit_note.csv`, `gstr2b_092026_debit_note.json` | register line 9 and `cdnr/0/nt/1` (`typ` "D"): SS/DN/0007, ZZZ Steel Traders, 25 Sep, taxable 5,000.00, CGST 450.00, SGST 450.00 | matched debit note, +900.00. Register ITC 59,422.21 / 12,150.00 / 12,150.00 / 0.00 / **83,722.21**; GSTR-2B 48,784.21 / 14,670.00 / 14,670.00 / 0.00 / **78,124.21**; eligible 46,400.00 / 8,550.00 / 8,550.00 / 0.00 / **63,500.00**; on hold unchanged **20,222.21** |
| 3b register debit note only | `purchase_register_2026-09_debit_note.csv` with the base statement | as 3a, register side only | SS/DN/0007 **missing_in_gstr2b** 900.00; eligible **62,600.00**; on hold 13,022.21 / 4,050.00 / 4,050.00 / 0.00 / **21,122.21** |
| 3c reverse charge | `purchase_register_2026-09_reverse_charge.csv`, `gstr2b_092026_reverse_charge.json` | VL/889 (a goods transport agency) booked at register line 9 (CGST 720.00, SGST 720.00) and `b2b/3/inv/0` `rev` "Y" | **not matched, pending a CA ruling**: listed in `not_matched` (reason `reverse_charge`), counted in no total; register ITC **82,822.21**, GSTR-2B 48,784.21 / 13,500.00 / 13,500.00 / 0.00 / **75,784.21**, eligible **62,600.00** (never 64,040.00), on hold **20,222.21**; outcome unknown, `ruling.gstr2b_reverse_charge` |
| 3d amendments | `gstr2b_092026_b2ba.json`, `gstr2b_092026_cdnra.json` | `b2ba/0/inv/0`: HF-2026-071 (Hosur Fasteners, original 20 Aug) amended to taxable 22,000.00, CGST 1,980.00, SGST 1,980.00; `cdnra/0/nt/0`: credit note SS/CN/0019 (Steel Traders, 18 Aug) amended to taxable 4,000.00, CGST 360.00, SGST 360.00 | pending a CA ruling: `not_matched` (reason `amendment`); the rest of the match and all totals exactly as section 2; `ruling.gstr2b_amendments` |
| 3e ISD | `gstr2b_092026_isd.json` | `isd/0/doclist/0`: ISD invoice ISD/26/0042 from 27ZZZCN7007G1ZV, IGST 3,600.00 | pending: `not_matched` (reason `isd`); rest as section 2; `ruling.gstr2b_isd` |
| 3f imports | `gstr2b_092026_impg.json`, `gstr2b_092026_impgsez.json` | `impg/0`: bill of entry 7012345, INMAA1, taxable 1,50,000.00, IGST 27,000.00; `impgsez/0/boe/0`: bill of entry 7023456 from SEZ unit 33ZZZCE8008H1Z6, taxable 50,000.00, IGST 9,000.00 | pending: `not_matched` (reason `import_of_goods`); rest as section 2; `ruling.gstr2b_imports` |

Sources: CGST Act s.16(2)(a) and CGST Rules rule 36(4) (ITC on a tax invoice **or debit note**);
GSTN GSTR-2B FAQ, https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm (debit notes in
Part A with invoices; reverse charge to GSTR-3B 3.1(d) and 4(A)(3) on payment of tax; ISD to
4(A)(4); imports from ICEGATE to 4(A)(1); amendments in the next open GSTR-2B as revised details
with the delta in the summary).

**Rulings a CA must give before these become figures:** the ITC treatment and timing of
reverse-charge documents, of amendments to an earlier period's document, of ISD credit, and of
imports (including the register row a bill of entry is matched with). Until then Lodgr reports
them, with lineage, as not matched and the run as unknown.

## 4. Several purchase registers for one month (ISS-0063, added 2026-12-23, awaiting CA sign-off)

Built in the tests from the September register (line numbers are its own) against the unchanged
`gstr2b_092026.json`. A document is identified by supplier GSTIN, type, number and the financial year
of its date: the number is "unique for a financial year" (CGST Rules rule 46(b) for invoices, rule
53(1A)(c) for credit and debit notes,
https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter6/rule46_v1.00.html
and `rule53_v1.00.html` beside it, both read 2026-12-23). Rules: `tests/scenarios/in/test_itc_match_in.py`,
"Several purchase registers". Totals are IGST / CGST / SGST / cess / total.

| Variant | Registers | Expected |
|---|---|---|
| 4a saved again | the register, then the same rows with CRLF line endings, in reverse order, or with a byte order mark, quoted cells and `100000` for `100000.00` | section 2 exactly (register ITC **82,822.21**, on hold **20,222.21**); lines 2-8 of the second reported as set aside |
| 4b one more booking | the register and the same with VL/889 added at line 9 (15 Sep, taxable 8,000.00, CGST 720.00, SGST 720.00, as in GSTR-2B `b2b/3/inv/0`) | **unknown** in either order since 2026-12-31 (4d). With the shorter one withdrawn VL/889 is matched: register 59,422.21 / 12,420.00 / 12,420.00 / 0.00 / **84,262.21** (82,822.21 + 1,440.00); eligible 46,400.00 / 8,820.00 / 8,820.00 / 0.00 / **64,040.00** (62,600.00 + 1,440.00); on hold 84,262.21 - 64,040.00 = **20,222.21**, unchanged; GSTR-2B unchanged |
| 4c other values | the second gives KP/0915 13,245.60 and IGST 2,384.21; or dates HF-2026-118 29 Sep; or has KP/0915 twice | **unknown**, both registers named, no figure |
| 4d a document on one only | one lacks YD/26/3344; or lacks VL/889, which the other has; or has lines 2-4 of the other's 2-8; or has lines 5-8 where the other has 2-6; or books MT-7802 under 29ZZZCM2002B1ZH | **unknown** in either order, both registers named, the rows that one of them lacks listed, no figure |
| 4e separate registers | lines 2-4 and 5-8 (half-months), or lines 2, 4, 7 and 3, 5, 6, 8 (branches); alone, or with the whole month uploaded before, between or after them; or the whole month, lines 2-3, line 4, lines 5-8 and these once more with CRLF line endings (2027-01-01) | section 2 exactly; the later copy of each document reported as set aside |
| 4f booked twice in one register | the register with line 2 (SS/26-27/0451) again at line 9; alone, or saved again | register 59,422.21 / 20,700.00 / 20,700.00 / 0.00 / **1,00,822.21** (82,822.21 + 18,000.00); eligible **62,600.00**; on hold 13,022.21 / 12,600.00 / 12,600.00 / 0.00 / **38,222.21** (20,222.21 + 18,000.00); line 9 is missing_in_gstr2b 18,000.00 |
| 4g other months | the register plus two August invoices, then a quarterly one with one of them at another amount, September unchanged and an October invoice | section 2 exactly |
| 4h two financial years | SS/0001 of 31 Mar 2026 (1,000.00, CGST 90.00, SGST 90.00) and SS/0001 of 1 Apr 2026 (2,000.00, CGST 180.00, SGST 180.00), one register and one GSTR-2B each, matched for March and April together | two invoices, both matched: register = eligible = 0.00 / 270.00 / 270.00 / 0.00 / **540.00** (180.00 + 360.00) |
| 4i a file once more (ISS-0069; changed 2026-12-31) | the register (A), 4b's (B), then A's file again | **unknown** before and after the third upload: line 9 of B (VL/889) is not on A; named are B and the first upload of A. Both uploads of A withdrawn: 4b's figures. A uploaded once more and B withdrawn: section 2 exactly |
| 4j (ISS-0069; changed 2026-12-31) | the same files in another order | as 4i: the upload order decides nothing |
| 4k zeros and spaces (ISS-0069) | the register with KP/915 and "YD/26/ 3344" for KP/0915 and YD/26/3344 | four entries missing on the other side; eligible 45,000.00 / 8,100.00 / 8,100.00 / 0.00 / **61,200.00** (62,600.00 - 1,400.00); on hold 14,422.21 / 3,600.00 / 3,600.00 / 0.00 / **21,622.21** |
| 4l small letters (ISS-0069) | the register with every number in lower case, or only the credit note ss/cn/0032 | section 2 exactly, numbers shown as the register writes them. Note for the **six** documents of lines 2-7, which GSTR-2B has too (not hf-2026-118 of line 8), or for the credit note alone. Compared as written: eligible 0.00, on hold **82,822.21**; or, for the credit note, eligible 62,600.00 + 1,800.00 = **64,400.00** and on hold 82,822.21 - 64,400.00 = 18,422.21 |
| 4m a copy in small letters (ISS-0069) | the register, then a copy with every number, or yd/26/3344 alone, in lower case; or three registers: ss/cn/0032 in the first, all as in section 1 in the second, ss/cn/0032 and yd/26/3344 in the third | section 2 exactly, numbers shown as the first writes them; lines 2-8 of each later one reported as set aside. Note for all **seven** documents, HF-2026-118 with no number of GSTR-2B; for the **one**; or for the **two**. It cites the row on every register and the GSTR-2B document, and gives each way to write the number once |
| 4n other values (ISS-0069) | kp/0915 at 12,345.60, then KP/0915 at 13,245.60 | **unknown**, both registers named, the two rows in one finding, no note |
| 4o set aside (ISS-0069) | the register with vl/889 at line 9 against 3c's GSTR-2B (reverse charge) | the row is set aside with its document: register ITC **82,822.21**, eligible **62,600.00**, on hold **20,222.21**; `ruling.gstr2b_reverse_charge`. Note for vl/889 (register) and VL/889 (GSTR-2B) |
| 4p small letters in GSTR-2B (ISS-0069) | the register, or the one with ss/cn/0032, against a GSTR-2B with ss/cn/0032 | section 2 exactly. Note for SS/CN/0032 (register) and ss/cn/0032 (GSTR-2B); none when both write it alike |
| 4q both in one register (ISS-0069) | the register with ss/26-27/0451 (line 2 in small letters) again at line 9 | as 4f: register **1,00,822.21**, eligible **62,600.00**, on hold **38,222.21**, line 9 missing_in_gstr2b 18,000.00; no note |
| 4r set aside, small letters in GSTR-2B (ISS-0069) | the register with VL/889 at line 9, and Vl/889 at line 10 from ZZZ Hosur Fasteners, against 3c's GSTR-2B with vl/889 | line 9 is set aside with its document, with a note; line 10 is missing_in_gstr2b, +1,440.00: register ITC **84,262.21** (82,822.21 + 1,440.00), eligible **62,600.00**, on hold **21,662.21** (20,222.21 + 1,440.00); its advice points at the document that is set aside |
| 4s both in one register, small letters first (ISS-0069) | the register with ss/26-27/0451 at line 2 and SS/26-27/0451 at line 9 | the figures of 4q; line 9, written as in GSTR-2B, is matched and line 2 is missing_in_gstr2b; no note |
| 4t one branch twice (2026-12-31) | lines 2, 4; lines 2, 4, 7 (one branch, older and full); lines 3, 5, 6, 8 (the other) | **unknown** in all six orders: MT-7802 (line 7) is not on the first and not on the third either; only the first two are named |
| 4u the longer one saved again (2026-12-31) | the register without line 5 (YD/26/3344); the register; the same with CRLF line endings | **unknown** in all six orders, all three named: two copies of one register are not two witnesses |
| 4v the month in two sets (2026-12-31) | by half-month, lines 2-4 and 5-8; by branch, lines 2, 4, 7 and 3, 5, 6, 8 | **unknown**, all four named with their 14 rows: every document is on two of the files, but no file has all that another has. With either set withdrawn: section 2 exactly |
| 4w what the firm does then (2026-12-31) | (1) lines 2, 4, 7 and line 5 with IGST 1,440.00 for 1,400.00 (Hosur Road), and lines 3, 5, 6, 8 (Peenya); (2) the register with 1,440.00 on line 5, an old export, and the register; (3) lines 2-5 and lines 5-8; (4) lines 2, 4, 7 and the register | **unknown** each time. (1), (3): Hosur Road's without line 5, or the second part from line 6, is uploaded first: still unknown; then the wrong one is withdrawn: section 2 exactly. (2), (4): the old export, or Hosur Road's, is withdrawn, as the other has all of its purchases: section 2 exactly. In (1), Hosur Road's withdrawn and none in its place: eligible 46,400.00 / -900.00 / -900.00 / 0.00 / **44,600.00**, so 18,000.00 of credit is lost and the return does not say so |
| 4x what two of them have in common (2027-01-02) | lines 2-4, to 12 September; the same saved again with CRLF line endings; lines 4-8, from the 12th, with kp/0915 for KP/0915 | **unknown** in all six orders. The third one and each of the other two have 1 document in common, KP/0915 of 33ZZZFK3003C1ZJ, and that is the one that stands in both parts of the month by mistake. The first two are the same, and nothing is said of them |

4b, 4d, 4e, 4i, 4j, 4t, 4u and 4v follow the user's decision of 2026-12-31: "the rule you approved today for sales registers: if two
registers differ, the figure stays empty until the wrong one is withdrawn, whatever the upload order." Before, the register
uploaded last counted when it had everything the earlier one had.

4l-4s follow the user's decision of 2026-12-31 on ISS-0069: one document, with a note. The note is the finding
`number_written_differently`: for each such document, how the registers and GSTR-2B write its number.

Source for 4l-4s: GSTN, "Advisory on Case Insensitivity in IRN Generation", 4 April 2025,
https://www.gst.gov.in/newsandupdates/read/592 (read 2026-12-31): from 1 June 2025 document numbers are turned
into upper case before the IRN is made, in line with GSTR-1, which already ignores case.

For a CA to confirm: that a document which only one of two registers has must be decided by a person (4d),
rather than counted or left out; and that two document numbers of one supplier, type and year that differ only in
upper and lower case are one document (4l-4s).

## 5. Bank statements that overlap, are exported again or do not run on (ISS-0057, ISS-0108, added 2026-12-31, awaiting CA sign-off)

Built in the tests from the three bank statements of section 1 and the rows below, against the unchanged Tally
export. Rules: `tests/scenarios/in/test_bank_reco_in.py`, "The bank statements". The layout is still Lodgr's
own (banks publish no standard), so which exports a bank offers is an assumption, not a source. That banks
send statements of account monthly is in the RBI's Master Circular on Customer Service in Banks, para 5.6.5
(https://www.rbi.org.in/Scripts/BS_ViewMasCirculardetails.aspx?id=9862, read 2026-12-31).

Rows added (date, signed amount, Closing Balance):

| Row | Date | Amount | Balance |
|---|---|---|---|
| June line | 29/06/2026 | +10,000.00 | 5,00,000.00 (5i, first case: 4,00,000.00) |
| October line | 05/10/2026 | -18,000.00 (cheque 000103) | 5,66,733.95 |
| 5f out, back | 20/07/2026 | -500.00, then +500.00 | 1,000.00, then 1,500.00 |
| 5f day before | 19/07/2026 | +1,500.00 | 1,500.00 |
| 5g second payment | 10/08/2026 | -25,000.00 | 7,05,989.50; every later balance is 25,000.00 lower than in section 1 |
| 5j | 19/07; 20/07; 21/07; 22/07/2026 | +10,000.00; -500.00, +500.00, -500.00, -200.00; +700.00; -50.00 | 10,000.00; 9,500.00, 10,000.00, 9,500.00, 9,300.00; 10,000.00; 9,950.00 |
| August's opening row, closing row | 01/08/2026, 31/08/2026 | none | 5,19,989.50, 7,67,224.07 |
| 5p-5s in, out | 20/07/2026 | +500.00, then -500.00 | 1,500.00, then 1,000.00 (the two lines of 5f, the other way round) |
| 5s before them | 20/07/2026 | -200.00, then -500.00 | 1,500.00, then 1,000.00 (so 1,700.00 at the start) |
| 5t | 30/06/2026; 05/08/2026 | +500.00, -500.00; +200.00 | 1,500.00, 1,000.00; 1,700.00 |
| 5p-5t balance rows | as said there | none | as said there |

| Variant | Statements | Expected |
|---|---|---|
| 5a two months each | July and August; August and September | section 1 exactly; August's four lines on the later upload set aside |
| 5b one line more | August up to the 18th; all of August; July; September | section 1 exactly; the three lines of 5, 10 and 18 August on the later upload set aside |
| 5c a year and its months | one export from June to October, newest first; July; August; September | section 1 exactly; the twelve lines of the period on the later uploads set aside (not the lines of June and October, which are outside it) |
| 5d saved again | the quarter, and the same with CRLF line endings, or the very same file once more | section 1 exactly; lines 2-13 of the second set aside |
| 5e newest first | July, or the whole quarter, newest first (two lines on 31 July) | section 1 exactly; no finding |
| 5f back to the balance it had | 20 July alone; and its copy; and, listed newest first, with the day before | bank net -500.00 + 500.00 = **0.00**, two lines missing in books, never four. Alone the day can start at 1,500.00 (out, back) or at 1,000.00 (back, out): opening and closing **null**, `line_order_not_settled`. With the day before: **1,500.00** and **1,500.00** |
| 5g two equal payments | July and August with the second payment, and September; or September's statement has all of August too | vouchers 8 and 9 both matched (9 matches, duplicates 0.00); closing 5,84,733.95 - 25,000.00 = **5,59,733.95**; bank net **59,733.95** = 15,923.95 + 18,000.00 (unpresented) + 34,810.00 - 9,000.00 |
| 5h no August | July; September | **unknown**: 5,19,989.50 on 31 July, 6,17,224.07 + 1,50,000.00 = 7,67,224.07 before 2 September; missing **2,47,234.57** |
| 5i edges | (1) June at 4,00,000.00, the quarter | section 1 exactly, with the break 4,00,000.00 to 5,00,000.00: **1,00,000.00** |
| | (2) June at 5,00,000.00, August, September | opening 7,55,989.50 - 2,36,000.00 = **5,19,989.50**, closing 5,84,733.95, bank net **64,744.45**; July's four vouchers missing in bank with the cheque of 29 September: 1,18,000 - 45,000 - 30,000 - 22,420.50 - 18,000 = **2,579.50**; 15,923.95 - 2,579.50 + 25,000.00 + 35,400.00 - 9,000.00 = 64,744.45. Break **19,989.50** |
| | (3) July, August, October | closing **7,67,224.07**, bank net **2,67,224.07**; missing in bank -1,50,000.00 - 67,890.12 - 18,000.00 = **-2,35,890.12**; 15,923.95 + 2,35,890.12 + 25,000.00 - 590.00 - 9,000.00 = 2,67,224.07. Break 7,67,224.07 to 5,66,733.95 + 18,000.00 = 5,84,733.95: **-1,82,490.12** |
| 5j in doubt | 19 July and the first charge; the credit; the second charge and 200.00 | **unknown**, `repeat_not_settled` on the two charges. With a statement of 19-22 July as well: 20-21 July net **0.00**, 10,000.00 to 10,000.00, both charges counted |
| 5k a line lacking | the quarter; August without the payment of the 10th | **unknown**, a finding on the second file |
| 5l nothing in the month | July alone, or July with August's opening row; period August | **unknown**, `no_line_in_period` |
| 5m opening and closing rows | the quarter; August with both rows | section 1 exactly; August's four lines on the later upload set aside, the two rows named nowhere |
| 5n opening row, first line missing | August's opening row, then the lines from the 10th; period August | **unknown**: 5,19,989.50 against 7,30,989.50 + 25,000.00 = 7,55,989.50; missing **2,36,000.00** |
| 5o a blank balance | the quarter with 10 August's Closing Balance blank | **unknown**, that document named as unreadable |
| 5p a day and its balance rows | 20 July, in and out, with rows of 1,000.00 or of 1,500.00: before and after the lines, on the 20th or on the 1st and the 31st; only before, on the 20th or the 19th; only after, on the 20th; listed oldest or newest first | as listed the day runs 1,000.00, 1,500.00, 1,000.00; from the bottom 1,500.00, 1,000.00, 1,500.00. A row of 1,000.00 fits only the first, one of 1,500.00 only the second. Opening and closing are the row's balance, net **0.00**, no finding |
| 5q rows that settle nothing | the same two lines with a row of 1,500.00: only after them, on the 21st; only before them, on the 1st; between them; in a file of its own | as 5f alone: both **null**, `line_order_not_settled` |
| 5r rows that fit neither way | a row of 1,000.00 before the lines and one of 1,500.00 after them | **unknown**: 1,000.00 + 500.00 - 500.00 is not 1,500.00; **500.00** missing |
| 5s the rows and another file | (1) -200.00, -500.00, +500.00; and the day with rows of 1,000.00 | the first file closes at 1,500.00, the second starts at 1,000.00, so its +500.00 is the first one's last line: four lines, 1,700.00 - 200.00 - 500.00 + 500.00 - 500.00 = **1,000.00**, net **-700.00**; one line set aside |
| | (2) the two lines without rows; and with rows of 1,000.00 | two lines, **1,000.00** and **1,000.00**; two set aside |
| 5t a month missing beside it | 30 June with rows of 1,000.00; August from 1,700.00 - 200.00 = 1,500.00; period June to August | **unknown**: 1,000.00 on 30 June, 1,500.00 before 5 August; missing **500.00** |
| 5u a day that lacks a file, after the period | 31 July +10.00 110.00, -10.00 100.00 (newest first); 1 August +10.00 120.00, *-20.00 100.00*, +5.00 105.00, a file for each; period July | without the file in italics 1 August begins with 120.00 - 10.00 = 110.00 or with 105.00 - 5.00 = 100.00, and 31 July can end with either: opening and closing **null**, `line_order_not_settled`. With it 1 August begins with 110.00: **110.00** and **110.00**. Net **0.00** both times |
| 5v the same before the period | 30 June -1.00 102.00, +1.00 104.00, a file for each (between them the bank has +1.00 103.00); 1 July -2.00 102.00, +2.00 104.00; 2 July +2.00 106.00, -1.00 105.00; period July | nothing is missing in July: 2 July begins with 106.00 - 2.00 = 104.00, so 1 July ends with it and began with it. **104.00** and 104.00 - 2.00 + 2.00 + 2.00 - 1.00 = **105.00**, net **1.00**, no finding |
| 5w two days that contradict each other | 30 July -5.00 80.00; 31 July -20.00 80.00, +20.00 100.00; 1 August +10.00 110.00; period July | 30 July ends with 80.00, so the +20.00 came first and 31 July ends with 80.00; 1 August begins with 100.00, so it came last and 31 July ends with 100.00. Opening 80.00 + 5.00 = **85.00**, closing **null**, net **-5.00**; the break 80.00 to 100.00, **20.00**, and `line_order_not_settled`. With 510.00 on 1 August, which begins with 500.00 then, no order of 31 July leads there: closing **80.00** as 30 July shows, and only the break, 80.00 to 500.00, **420.00** |
| 5x the rows of a day against another file | period 6 to 20 July. 10 July +100.00 1,500.00. 20 July +500.00 1,500.00, -500.00 1,000.00, then a row of 21 July, 1,000.00 | (1) 10 July ends with 1,500.00, so the -500.00 came first and the day ends with 1,500.00; but the row says 1,000.00. Opening 1,500.00 - 100.00 = **1,400.00**, closing **null**, net **100.00**, `line_order_not_settled` |
| | (2) and a file of 20 July, +70.00 1,570.00 | it begins with 1,500.00, against the row as well: closing **null**, net **170.00**, the three lines of the day named |
| | (3) and a file of 10 July +100.00 1,500.00; 20 July -500.00 1,000.00, +500.00 1,500.00; 21 July -500.00 1,000.00 | it has the two lines and shows their order, and that the row is the balance after the -500.00 of 21 July: **1,400.00** and **1,500.00**, net **100.00**, three lines set aside |
| | (4) 6 July +500.00 2,800.00, -500.00 2,300.00, then a row of 6 July, 2,300.00; 10 July, after a row of 8 July, 2,800.00: -500.00 2,300.00, +500.00 2,800.00 | 6 July ends with 2,300.00, by its own row; from there the lines of 10 July end with 2,300.00, after their own row with 2,800.00. Opening **2,300.00**, closing **null**, net **0.00** |
| | (5) (1) with a row of 1,500.00 between the two lines in place of the one after them | the row may only repeat the balance of the line above it, in a file that is listed newest first: **1,400.00** and **1,500.00**, no finding |
| 5y a stray quotation mark | July with the mark `"` in place of a cell on two lines: (1) the Narration of lines 2 and 3; (2) the Chq./Ref.No. of the first and the last line, after a narration that takes the lines 2 and 3 of the file, and August; (3) the Value Dt of lines 3 and 4; (4) CRLF and blanks around each cell, a mark before the name of line 2 and after the name of line 3 | **unknown**, that document named, and its line **2**, **3**, **3** and **2**. Before: (1) and (4) ok: +1,18,000.00 is in the narration and -45,000.00 5,73,000.00 stands beside 3 July, so opening 5,73,000.00 + 45,000.00 = 6,18,000.00, net 19,989.50 - 1,18,000.00 = -98,010.50. (2) ok: one line, -590.00 5,19,989.50; opening 5,20,579.50. (3) unknown, but for a missing statement: 6,18,000.00 against 5,43,000.00 + 30,000.00 = 5,73,000.00 |
| 5z a narration over several lines | the quarter, CRLF, each Narration of two or three lines with commas, dates, amounts such as 1,18,250.00 and 1,00,000.00 at the end of a line, and marks written twice | section 1 exactly, each line cited where it begins; no finding |

5p-5t follow the user's decision of 2026-12-31 on ISS-0108: the balance rows of a one-day statement say which way
it runs. 5q is Team 1's ruling: what may be the balance of another time settles nothing.

5u-5w were added on 2027-01-02 (ISS-0157, Team 1's ruling). Before, 5u had 100.00 at both ends and no finding, 5v was unknown,
and 5w closed at 80.00: the day before was believed.

5x was added on 2027-01-02 (ISS-0136, Team 1's ruling). Before, (1) and (2) closed at 1,500.00 and 1,570.00 and (4) at 2,300.00, without a
finding. Counted by Team 1 in 20,000 made-up accounts of files of one day, half of their closing rows of a later time: 18 of 30,638 right balances
(0.06 %) are null now, and with a file missing 16 of 26,431, and 2 of 3 wrong ones. None had amounts to the cent.

5y and 5z were added on 2027-01-02 (ISS-0146, Team 1's ruling). In 3.2 million made-up statements with two to five marks in any cells, each line that was hidden
without the file being unreadable anyway was noticed, except where a mark also stood in the place of a date, an amount or a balance, which takes four marks.

For a CA to confirm: that a run with a break beside the period is still a result (5i), with the finding, and
not refused.

## 6. What Tally really writes (added 2027-01-01, for bank reconciliation only)

The rules are in `tests/m2_support.py` item 4, the cases in `tests/scenarios/in/test_tally_exports_in.py`. The vouchers are those of
section 1, so `expected/bank_reco.json` holds for each of these files as it stands, with the same `voucher:<n>`.

**Where it comes from.** Tally's help does not mention it. On 2027-01-01 public exports on GitHub were looked at; they were
only counted, and nothing of them is copied here. All 24 files looked at for it have the reference `&#4;` before words that Tally
reserves. Of 67 files with vouchers 29 have it, and Lodgr could read none of those. XML 1.0 forbids the character, also as a reference:
https://www.w3.org/TR/xml/#charsets, https://www.w3.org/TR/xml/#sec-references ("Legal Character").

| File | Header | What else |
|---|---|---|
| `documents/tally_daybook_2026q2_reserved_words.xml` | `TALLYREQUEST` "Import Data", as in a file that a person exports | two masters before the vouchers; 115 references `&#4;` |
| `documents/tally_daybook_2026q2_reserved_words_utf16.xml` | the same | the same text in UTF-16, little end first, with its mark and CRLF line endings |
| `sim/tally.json`, `narmada-hardware-as-tally-answers` | `VERSION` 1, `STATUS` 1, no `TALLYREQUEST`, as Tally's help shows an answer | no masters; 112 references `&#4;` |

The reserved words stand in the elements in which the public exports have them: `VCHGSTCLASS` and `STATENAME` of a voucher;
`GSTCLASS`, `GSTOVRDNINELIGIBLEITC` and `GSTOVRDNISREVCHARGEAPPL` of a ledger line; `PARENT`, `PRIMARYGRPPARENT` and `TAXUNITNAME` of the
masters. Lodgr reads none of these elements. **Not verified:** the files were not made with Tally. In which object exactly each element stands, and
what else a real export has, only a real one can show.

**How much of it an upload can hold** (ISS-0148). Counted in the files above with a script of Team 1's own, not with Lodgr. An upload has at most 25 MB
(26,214,400 bytes), so an export as dense as these has about 600,000 elements and attributes. The limit is 1,000,000, or 26 bytes for each; Tally writes the
name of an element twice, and a line break and spaces before it. Its help says nothing of the size of an export. **Not verified:** how many a real export
has for its size.

| File | Bytes | Elements | Attributes | Deep | Bytes for each | In 25 MB |
|---|---|---|---|---|---|---|
| `documents/tally_daybook_2026q2.xml` | 11,781 | 247 | 28 | 7 | 42.8 | 611,914 |
| `documents/tally_daybook_2026q2_reserved_words.xml` | 19,560 | 366 | 48 | 8 | 47.2 | 554,845 |
| `sim/tally.json`, `narmada-hardware-as-tally-answers` | 18,904 | 355 | 42 | 7 | 47.6 | 550,525 |

What the tests change, and what comes of it (rupees, dates of section 1):

| Change | Expected |
|---|---|
| the bank's ledger of v3, v4, v7 and v10 is `&#4; ZZZ Bank Current Account`, the same without the space, with `&#4;` for the first space, or with the character at its end | four other ledgers: -45,000.00, -30,000.00, +2,36,000.00 and -8,765.43 are missing in books; four pairs are left |
| the party of v9 is `&#4; Cauvery Electricals` | another party than v8's: no duplicate; -25,000.00 is missing in bank |
| the bank's ledger is `ZZZ Bank – S&P (₹)`, written with references in three ways; v8 and v9 have one party and one narration, each written in two ways | section 1 exactly |
| v3 has `4&#4;5000.00` on the bank's ledger | **unknown**, the export named |
| the answer has STATUS 0, no voucher, is cut in half or names an unknown encoding | **unknown**, `connector.tally` |

## 7. A purchase in several lines (ISS-0137, added 2027-01-01, awaiting CA sign-off)

Many programs give a register one line for each tax rate on an invoice. GSTR-2B has one set of amounts for the invoice: amounts by
rate are not in it since October 2024 (GSTN, Matching Offline Tool, manual, section G.2 step 16,
https://tutorial.gst.gov.in/downloads/matchingtool.pdf, read 2027-01-01), and that tool compares the total taxable value and the taxes of
a document (question 23 there). Rules, accepted by the user on 2027-01-01: `tests/scenarios/in/test_document_in_several_lines_in.py`. Before
them no such line was matched, as it is not what GSTR-2B has.

**7a, the September register with a line for each rate** (`documents/purchase_register_2026-09_by_rate.csv`; two amounts are CGST + SGST, one
is IGST; the number in brackets is the line):

| Document | goods at 5 % | goods at 18 % | goods at 40 % | together, as in section 2 |
|---|---|---|---|---|
| SS/26-27/0451 | 22,000.00, 550.00 + 550.00 (2) | 65,000.00, 5,850.00 + 5,850.00 (3) | 13,000.00, 2,600.00 + 2,600.00 (4) | 1,00,000.00, 9,000.00 + 9,000.00 |
| MT-7781 | 55,000.00, 2,750.00 (5) | 1,62,500.00, 29,250.00 (6) | 32,500.00, 13,000.00 (7) | 2,50,000.00, 45,000.00 |
| KP/0915 | 2,200.00, 110.00 (8) | 8,845.60, 1,592.21 (9) | 1,300.00, 520.00 (10) | 12,345.60, 2,222.21 |
| YD/26/3344 | 2,200.00, 110.00 (11) | 4,277.77, 770.00 (12) | 1,300.00, 520.00 (13) | 7,777.77, 1,400.00 |
| SS/CN/0032, credit note | 2,200.00, 55.00 + 55.00 (14) | 6,500.00, 585.00 + 585.00 (15) | 1,300.00, 260.00 + 260.00 (16) | 10,000.00, 900.00 + 900.00 |
| MT-7802 | 22,000.00, 1,100.00 (17) | 25,000.00, 4,500.00 (18) | 13,000.00, 5,200.00 (19) | 60,000.00, 10,800.00 |
| HF-2026-118 | 8,800.00, 220.00 + 220.00 (20) | 26,000.00, 2,340.00 + 2,340.00 (21) | 5,200.00, 1,040.00 + 1,040.00 (22) | 40,000.00, 3,600.00 + 3,600.00 |

Expected: section 2 exactly, with one entry for each document that cites its three lines. The same if only MT-7781 is in three lines. Before the
rules: with MT-7781 alone in three lines eligible 62,600.00 - 45,000.00 = **17,600.00**; with all seven no figure, as the credit note was not
matched either.

**7b, small documents**, 35 in 93 lines of one register, against a GSTR-2B with these documents only. They are invoices of ZZZ Machine Tools
(27ZZZCM2002B1ZL) of 9 September with IGST, if nothing else is said. Their lines (taxable value, IGST):

| `5` | `18` | `40` | `exempt` | `free` | `whole` | `part` | `rest` | `half` | `cess` |
|---|---|---|---|---|---|---|---|---|---|
| 400.00, 20.00 | 500.00, 90.00 | 100.00, 40.00 | 300.00, 0.00 | 0.00, 0.00 | 900.00, 110.00 | 200.00, 36.00 | 300.00, 54.00 | 450.00, 81.00 | 100.00, 40.00, cess 12.00 |

`whole` is `5` and `18` in one line, `part` and `rest` are `18` in two.

| | Lines | GSTR-2B | matched with it | left: missing_in_gstr2b, on hold |
|---|---|---|---|---|
| L/01 | 18, 5 | 500.00, 90.00 | 18 | 5: 400.00, 20.00 |
| L/02 | 18, exempt | 500.00, 90.00 | 18 | exempt: 300.00, 0.00 |
| L/03 | whole, whole | 900.00, 110.00 | whole | whole: 900.00, 110.00 |
| L/04 | whole, 5, 18 | 900.00, 110.00 | whole | 5, 18: 900.00, 110.00 |
| L/05 | 5, 18 | 900.00, 110.00 | both | |
| L/06 | 5, 18, 40 | 1,000.00, 150.00 | all three | |
| L/07 | 5, 18, exempt | 1,200.00, 110.00 | all three | |
| L/08 | 18, exempt | 800.00, 90.00 | both | |
| L/09 | half, half | 900.00, 162.00 | both | |
| L/10 | 18, free | 500.00, 90.00 | both | |
| L/11 | 5, cess | 500.00, 60.00, cess 12.00 | both, 72.00 | |
| L/12 | 5 of 12 September, 18 of 10 September | 900.00, 110.00 | both, dated 10 September | |
| L/13 | 5 as l/13, 18 as L/13 | 900.00, 110.00 for L/13 | both, with the note on capitals | |
| L/14 | 5, 18 | 900.00, 110.00 | both | |
| L/14, a debit note | 40, 5 | 500.00, 60.00 | both | |
| L/15 | 5, 18 | 900.00, 110.00 with `itcavl` "N" | both, no credit | |
| L/16 | 5, 18, exempt | 900.00, 110.00 | 5, 18 | exempt: 300.00, 0.00 |
| L/17 | 5, 18 as l/17; 5, 18 as L/17 | 900.00, 110.00 for L/17 | 5, 18 as L/17, so no note | 5, 18 as l/17: 900.00, 110.00 |
| L/18 | half, six times | 900.00, 162.00 | two of them | four: 1,800.00, 324.00 |
| L/19 | 5, 18, exempt, and once more | 1,200.00, 110.00 | 5, 18, exempt | 5, 18, exempt: 1,200.00, 110.00 |
| L/20 | 5, 18, exempt, and once more | 900.00, 110.00 | 5, 18 | exempt, 5, 18, exempt: 1,500.00, 110.00 |

| | Lines | together | GSTR-2B | entry |
|---|---|---|---|---|
| L/21 | 5, 18, 40 | 1,000.00, 150.00 | 900.00, 110.00 | amount_mismatch, -40.00 |
| L/22 | 5, 18, 5 | 1,300.00, 130.00 | 900.00, 110.00 | amount_mismatch, -20.00 |
| L/23 | half, half, half | 1,350.00, 243.00 | 900.00, 162.00 | amount_mismatch, -81.00 |
| L/24 | 5, 18, 5, part, rest | 1,800.00, 220.00 | 900.00, 110.00 | amount_mismatch, -110.00: twice in all, but not in two equal sets |
| L/25 | 5, 18 | 900.00, 110.00 | 900.00, 110.01 | amount_mismatch, 0.01 |
| L/26 | 5, 18 | 900.00, 110.00 | 900.01, 110.00 | amount_mismatch, 0.00 |
| L/27 | 5, 18 | 900.00, 110.00 | 900.00, CGST 55.00, SGST 55.00 | amount_mismatch, 0.00 |
| L/28 | 5, cess | 500.00, 60.00, cess 12.00 | 500.00, 60.00, cess 11.00 | amount_mismatch, -1.00 |
| L/29 | 5 | 400.00, 20.00 | 900.00, 110.00 | amount_mismatch, 90.00 |
| L/29, of ZZZ Yamuna Digital | 18 | 500.00, 90.00 | not there | missing_in_gstr2b, 90.00 |
| L/30 | 5, 18 | 900.00, 110.00 | not there | missing_in_gstr2b, 110.00 |
| L/31 | 5, 18 | 900.00, 110.00 | 900.00, 55.00 + 55.00 under 29ZZZCM2002B1ZH | gstin_mismatch, 110.00 |
| L/32 | 5, 18, exempt | 5 and 18: 900.00, 110.00 | as L/31 | gstin_mismatch, 110.00; and exempt left, 300.00, 0.00 |
| L/33 | 18, 5 | 900.00, 110.00 | 500.00, 90.00; and 400.00, 10.00 + 10.00 under 29ZZZCM2002B1ZH | 18 matched, 90.00; 5 left, a gstin_mismatch, 20.00 |

L/33 are two invoices with one number, of the supplier's two registrations, both booked under the first.

Totals (IGST / CGST / SGST / cess / total):

- Register: 110 + 90 + 220 + 220 + 110 + 150 + 110 + 90 + 162 + 90 + 60 + 110 + 110 + 110 + 60 + 110 (L/01 to L/15) = 1,912; 110 + 220 + 486 + 220 + 220
  (to L/20) = 1,256; 150 + 130 + 243 + 220 + 110 + 110 + 110 + 60 + 20 + 90 + 110 + 110 + 110 + 110 = 1,683; cess 12 + 12:
  4,851.00 / 0.00 / 0.00 / 24.00 / **4,875.00**.
- Eligible: 90 + 90 + 110 + 110 + 110 + 150 + 110 + 90 + 162 + 90 + 60 + 110 + 110 + 110 + 60 = 1,562; 110 + 110 + 162 + 110 + 110 = 602; 90 (L/33); cess 12:
  2,254.00 / 0.00 / 0.00 / 12.00 / **2,266.00**. Before the rules only L/01 to L/04, L/10 and L/33: 90 + 90 + 110 + 110 + 90 + 90 = **580.00**.
- GSTR-2B: 2,254.00 and, from L/21 on, 110 + 110 + 162 + 110 + 110.01 + 110 + 60 + 110 = 882.01; three times 55 + 55 (L/27, L/31, L/32) and 10 + 10
  (L/33); cess 12 + 11: 3,136.01 / 175.00 / 175.00 / 23.00 / **3,509.01**.
- On hold: 2,597.00 / 0.00 / 0.00 / 12.00 / **2,609.00**.

**7c, two financial years.** Y/1 of 31 March 2026 in two lines (`5`, `18`) and Y/1 of 1 April 2026 in two others (`5`, `cess`), each in the GSTR-2B of its
month, matched for March and April together: two documents, both matched, eligible 170.00 / 0.00 / 0.00 / 12.00 / **182.00** (110.00 + 72.00).

**7d, several registers.**

| Registers | Expected |
|---|---|
| 7a's, and once more in reverse order with CRLF line endings | section 2 exactly, cited from the first; lines 2-22 of the second set aside |
| one for each rate: lines 2, 5, 8 ... of 7a's; 3, 6, 9 ...; 4, 7, 10 ... | **unknown**, all three named, a finding for each of the seven documents: each file gives them other values. With 7a's uploaded and the three withdrawn: section 2 exactly |
| the September register and 7a's, in either order | **unknown**, both named, a finding for each of the seven documents: the sums are the same, but which file is right decides which lines are compared. With the September register withdrawn: section 2 exactly |

**7e, a credit note with other amounts, and a document that is set aside.**

- SS/CN/0032 with lines 15 and 16 only: 7,800.00, CGST = SGST 845.00, against 10,000.00 and 900.00. **No figure**, as in section 2a, and one
  amount_mismatch: -1,800.00 - (-1,690.00) = -110.00.
- SS/CN/0032 in all three lines, where GSTR-2B has it without tax. **No figure**, and one amount_mismatch: 0.00 - (-1,800.00) = 1,800.00. Before the
  rules the GSTR-3B had CGST = SGST 9,000.00, without a word of the 900.00 that the books take off each.
- VL/889 of 3c in two lines, 5,000.00 (450.00 + 450.00) and 3,000.00 (270.00 + 270.00): 3c's figures, both lines cited with the document that is
  set aside.

For a CA to confirm: that an invoice whose lines come to exactly what GSTR-2B has is matched with it; how exempt goods on a taxed invoice stand in
GSTR-2B, so that both ways are right (L/07 and L/16); and whether a paisa may lie between the books and GSTR-2B, where a program rounds the tax of
each line (L/25). GSTN's tool leaves that to the taxpayer, from 0 to 10 for each tax (question 25 of its manual). Lodgr allows nothing.

## 8. A file that was not read (ISS-0121, added 2027-01-01)

The rules are in `tests/scenarios/test_reconciled_without_a_file.py`. A reconciliation that Lodgr makes without one of the client's files is
what the other files give. That is no error, as nobody can tell what is in the file; but until ISS-0121 the result said nothing of it. Each example
changes one of the files above, and its figures follow from sections 1 and 2.

**8a, bank, July 2026** (1 to 31 July; opening 5,00,000.00). The bank moves +1,18,000.00, -45,000.00, -30,000.00, -22,420.50 and -590.00, and v2 to
v5 are all of it but the charges of 590.00.

| The second file | Closing balance | Bank net | Books net | `missing_in_books` | Unexplained |
|---|---|---|---|---|---|
| none: one statement, one export | 5,19,989.50 | 19,989.50 | 20,579.50 | -590.00 | 0.00 |
| the charges (statement line 6), with a column "Branch" | **5,20,579.50** | 20,579.50 | 20,579.50 | nothing | 0.00 |
| v4 and v5, and the file ends in the middle | 5,19,989.50 | 19,989.50 | 1,18,000.00 - 45,000.00 = **73,000.00** | -590.00, **-30,000.00, -22,420.50** | 19,989.50 - (73,000.00 - 53,010.50) = 0.00 |

**8b, GSTR-2B, September 2026.** Register lines 5, 7 and 8 are in a second file, with a column "Cancelled". Eligible is 18,000.00 + 45,000.00 - 1,800.00 =
**61,200.00**, without the 1,400.00 of YD/26/3344. That invoice and MT-7802 (10,800.00, in GSTR-2B under the GSTIN of Karnataka) are
`missing_in_register` beside VL/889 (1,440.00), though both are booked.

**8c, letters for zeros.** One amount of a file that Lodgr recognises: 618000.00 of July's statement (line 2), 35400.00 of September's (line 3), 45000.00 of
v3 on the bank's ledger, 250000.00 or 40000.00 of the register (lines 3 and 8), 250000 of `b2b/1/inv/0`. The run is unknown, as before, and now has the
list of all the files that it could not read.

## 9. The same Tally books exported twice (ISS-0147, added 2027-01-02, awaiting CA sign-off)

The rules are in `tests/scenarios/in/test_bank_reco_in.py`, "Two exports of the same books". The bank statements are those of section 1; v1 to v14 are its
vouchers, and the exports are cut from `documents/tally_daybook_2026q2.xml` in the test. That file has no GUID, as an export made by hand. Where the table says
"GUIDs", the test gives each voucher one of the form in Tally's help: 36 characters for the company, a hyphen and eight digits for the voucher
(https://help.tallysolutions.com/docs/faqs/faq/faq-import-and-export.htm, section 20, read 2027-01-02). The company is made up.

| Variant | Exports | Expected |
|---|---|---|
| 9a exported again | the golden export; the same with CRLF line endings; the same with GUIDs | section 1 exactly; the twelve vouchers v2-v5 and v7-v14 of the second and of the third are set aside. Before: 36 entries, books net 3 x 15,923.95 = 47,771.85 |
| 9b July and then the quarter | v2-v6; all, with another narration for v4 and each payment's number one higher, as if one had been entered before them (https://help.tallysolutions.com/use-voucher-numbering-methods/, "Renumber Vouchers"); GUIDs on both; in either order | section 1 exactly; July's four (v2-v5) are set aside on the later one. Before: 15,923.95 + 1,18,000.00 - 45,000.00 - 30,000.00 - 22,420.50 = 36,503.45 |
| 9c one GUID for all | all vouchers with the GUID of v1 and no number, and again with CRLF line endings | section 1 exactly, v8 matched and v9 the duplicate though nothing tells them apart; twelve set aside |
| 9d alike, and two | all but v9, and v9 by itself, as it is; the same with GUIDs, v9 with the number of v8 | section 1 exactly, v9 the duplicate; nothing set aside. So it was before |
| 9e another amount | v2-v6; all, with 31,000.00 for v4; GUIDs | **unknown**, both named, `voucher_differs`: v4 on both. For August alone they agree: 5,19,989.50 to 7,67,224.07, bank net 2,36,000.00 - 25,000.00 - 8,765.43 + 45,000.00 = **2,47,234.57**, books net 2,36,000.00 - 2 x 25,000.00 - 8,765.43 + 54,000.00 = **2,31,234.57**, duplicate -25,000.00, amount mismatch -9,000.00 |
| 9f cancelled in between | all; v2-v6 with GUIDs; all but v9 | **unknown**, the first and the third named, `not_on_every_export`: v9 on the first |
| 9g another date | all; all, with v14 on 1 October; GUIDs | **unknown**, both named, `voucher_differs`: v14 on both |
| 9h exported too early | v1 and v6; all, with GUIDs | both cover 25 June to 31 July, and the first lacks v2-v5: **unknown**, both named, `not_on_every_export`: these four on the second |

For a CA to confirm: that a firm would rather withdraw the older export than have Lodgr take the fuller or the later one. It is the user's decision of
2026-12-31 for registers, and Team 1 carried it over. **Not verified:** that each voucher in an export of Tally has its GUID, how Tally writes a voucher that
was cancelled, and that a program gives all its vouchers one GUID (Tally's help, section 3, says it of the Voucher ID, `REMOTEID`); only real exports can show it. If a
client keeps copies of one company in two places, both have its GUID (https://help.tallysolutions.com/synchronise-data/synchronisation-faq-tally/), so two different
vouchers may have one too. As soon as two of them differ in date or amount, the run is unknown, not some vouchers short; two that do not are named as copies.

## Expected outputs

- `expected/classification.json`: doc_type and format Intake must give each document.
- `expected/bank_reco.json`, `expected/gstr2b_itc.json`: matched pairs, the exact mismatch list
  (lineage as `{file, locator}`; tests swap in the uploaded document ids) and totals. Money is an
  exact two-decimal string.
