# Golden dataset: in-gstr3b-2026-09

checked_by: null
checked_on: null

Status: **awaiting sign-off by a practising CA.** Team 1 built the sales register and worked out
every expected figure by hand on 2026-12-02 (arithmetic below). Until a named CA with membership
number sets `checked_by` and `checked_on`, treat every expected figure as unverified.

## What it models

One synthetic CA firm (`firm-returns-in`) and the same synthetic client as `in-reco-2026q2`,
**ZZZ Narmada Hardware Supplies** (`in-ret-narmada`, Karnataka, GSTIN `29ZZZFN4321K1ZH`, monthly
GSTR-3B filer), drafting **GSTR-3B for September 2026** (`return.draft_requested`, form `GSTR-3B`,
2026-09-01..2026-09-30), then taking it through dry run, review, approval and export. Interfaces:
`tests/m3_support.py`. Users (partner, managers, preparer, article, client, viewer) are synthetic
and listed in `tests/m3_support.py` (`PEOPLE_IN`; ICAI numbers starting 99 are invented).

| File | Used for | Origin |
|---|---|---|
| `documents/sales_register_2026-09.csv` | Table 3.1 | new, synthetic |
| `in-reco-2026q2/documents/purchase_register_2026-09.csv` | Table 4(A)(5) (via the M2 ITC match) | **reused** from M2, unchanged |
| `in-reco-2026q2/documents/gstr2b_092026.json` | Table 4(A)(5) | **reused** from M2, unchanged |

Customer GSTINs use the `ZZZ` PAN prefix with a valid GSTN check character. No PAN, Aadhaar or bank
number appears (the canary tests add fake ones to copies).

**Sales register layout** (Lodgr's chosen layout, the books side; no statutory format):
`Customer GSTIN,Customer Name,Document Type,Document Number,Document Date,Place of Supply,Supply
Type,Taxable Value,IGST,CGST,SGST,Cess,Total`; dates DD-MM-YYYY; Supply Type `Taxable`, `Zero
Rated`, `Nil Rated`, `Exempted` or `Non-GST`; blank Customer GSTIN = unregistered customer.

## Source rows

| Line | Customer | Supply type | Taxable | IGST | CGST | SGST | In Sept? |
|---|---|---|---|---|---|---|---|
| 2 | ZZZ Tungabhadra Builders 29ZZZCT7007G1ZL (B2B intra) | Taxable | 2,40,000.00 | 0.00 | 21,600.00 | 21,600.00 | yes |
| 3 | ZZZ Vaigai Constructions 33ZZZCV8008H1ZP (B2B inter, POS 33) | Taxable | 1,85,500.50 | 33,390.09 | 0.00 | 0.00 | yes |
| 4 | Walk-in customers (B2C summary, intra) | Taxable | 48,305.08 | 0.00 | 4,347.46 | 4,347.46 | yes |
| 5 | ZZZ Shimsha SEZ Developers 29ZZZFS9009J1Z3 (SEZ, LUT) | Zero Rated | 3,10,000.00 | 0.00 | 0.00 | 0.00 | yes |
| 6 | ZZZ Bhadra Interiors 29ZZZCB1010K1ZB (B2B intra) | Taxable | 15,432.10 | 0.00 | 1,388.89 | 1,388.89 | yes |
| 7 | Walk-in (nil-rated goods) | Nil Rated | 12,000.00 | - | - | - | yes |
| 8 | Walk-in (exempt goods) | Exempted | 4,500.00 | - | - | - | yes |
| 9 | Walk-in (non-GST goods) | Non-GST | 7,250.00 | - | - | - | yes |
| 10 | ZZZ Tungabhadra Builders, 30-08-2026 | Taxable | 50,000.00 | 0.00 | 4,500.00 | 4,500.00 | **no** (August) |
| 11 | ZZZ Bhadra Interiors, 01-10-2026 | Taxable | 20,000.00 | 0.00 | 1,800.00 | 1,800.00 | **no** (October) |

Cess is 0.00 on every row. Each row's Total = taxable + taxes (checked).

## Expected draft (`expected/gstr3b_draft.json`)

Mapping (rules `in.gst.gstr3b.table_3_1_{a,b,c,e}`, source: GSTN FAQs on GSTR-3B, question 6,
https://tutorial.gst.gov.in/userguide/returns/GSTR3B.htm): 3.1(a) = Taxable rows; 3.1(b) = Zero
Rated (GSTR-1 6A exports, 6B SEZ); 3.1(c) = Nil Rated + Exempted (GSTR-1 Table 8 columns 2-3);
3.1(e) = Non-GST (Table 8 column 4). Each row has the five columns of Table 3.1 (taxable value,
integrated, central, state/UT tax, cess), each the sum over that row's register lines, as
recorded; every cell's lineage lists all of that row's lines.

- **3.1(a)** taxable = 2,40,000.00 + 1,85,500.50 + 48,305.08 + 15,432.10 = **4,89,237.68**;
  IGST **33,390.09**; CGST = 21,600.00 + 4,347.46 + 1,388.89 = **27,336.35**; SGST **27,336.35**;
  cess 0.00. Lineage lines 2, 3, 4, 6.
- **3.1(b)** taxable **3,10,000.00**, all taxes 0.00 (supply under LUT). Lineage line 5.
- **3.1(c)** taxable = 12,000.00 + 4,500.00 = **16,500.00**, taxes 0.00. Lineage lines 7, 8.
- **3.1(e)** taxable **7,250.00**, taxes 0.00. Lineage line 9.
- **4(A)(5)** (rule `in.gst.gstr3b.table_4_a_5`) = the M2 eligible ITC of in-reco-2026q2 (matched
  invoices SS/26-27/0451, MT-7781, YD/26/3344 less matched credit note SS/CN/0032): IGST
  **46,400.00**, CGST **8,100.00**, SGST **8,100.00**, cess 0.00 (total 62,600.00). Lineage: the
  four matched pairs (register lines 2, 3, 5, 6 and GSTR-2B `b2b/0/inv/0`, `b2b/1/inv/0`,
  `b2b/5/inv/0`, `cdnr/0/nt/0`). The 20,222.21 on hold (amount mismatch, GSTIN mismatch, missing
  in GSTR-2B) is **not** claimed.

Not prepared in this pass (named in `not_prepared`, never shown as 0.00): 3.1(d) inward reverse
charge (the register has no reverse-charge column), 3.1.1, 3.2, 4(A)(1)-(4), 4(B)(1), 4(B)(2),
4(C), 4(D)(1), 4(D)(2), 5, 5.1, 6.1 (payment of tax and ITC set-off).

## Expected export (`expected/gstr3b_export.json`)

The JSON export for the approved version, with `return_id`/`version` replaced by placeholders and
each figure's `label`, the `notice` and `not_prepared` left out (the tests check those
separately). `submitted_to_portal` is `false`: Lodgr exports, the human uploads.

## ISS-0038 variants (added 2026-12-07, awaiting CA sign-off)

Two copies of the sales register with lines appended after line 11 (lines 2-11 unchanged); the
tests upload each in place of `sales_register_2026-09.csv`.

`documents/sales_register_2026-09_notes.csv` (credit and debit notes in Table 3.1):

| Line | Document | Supply type | Date | Taxable | IGST | CGST | SGST | Effect in September |
|---|---|---|---|---|---|---|---|---|
| 12 | Credit Note NHS/CN/0011, Tungabhadra Builders (intra) | Taxable | 18-09-2026 | 10,000.00 | 0.00 | 900.00 | 900.00 | 3.1(a) minus |
| 13 | Debit Note NHS/DN/0004, Vaigai Constructions (POS 33) | Taxable | 25-09-2026 | 5,000.00 | 900.00 | 0.00 | 0.00 | 3.1(a) plus |
| 14 | Credit Note NHS/CN/0012, Bhadra Interiors | Taxable | 02-10-2026 | 1,000.00 | 0.00 | 90.00 | 90.00 | none (October) |
| 15 | Credit Note NHS/CN/0013, Shimsha SEZ Developers (LUT) | Zero Rated | 28-09-2026 | 10,000.00 | 0.00 | 0.00 | 0.00 | 3.1(b) minus |

- **3.1(a)** taxable 4,89,237.68 - 10,000.00 + 5,000.00 = **4,84,237.68**; IGST 33,390.09 +
  900.00 = **34,290.09**; CGST = SGST 27,336.35 - 900.00 = **26,436.35**; cess 0.00. Lineage
  lines 2, 3, 4, 6, 12, 13.
- **3.1(b)** 3,10,000.00 - 10,000.00 = **3,00,000.00**, taxes 0.00. Lineage lines 5, 15.
- 3.1(c), 3.1(e), 4(A)(5) as above.

Sources: CGST Act s.34(2), s.34(4) (a note is declared in the return for the month in which it is
issued); GSTN FAQs on GSTR-3B question 6 (3.1(a) and 3.1(b) include GSTR-1 9A, 9B, 9C; negative
values may arise due to credit notes). Rules `in.gst.gstr3b.table_3_1_a` / `_b` notes updated.

`documents/sales_register_2026-09_pos.csv` (tax head vs place of supply; the client's GSTIN
29ZZZFN4321K1ZH puts the supplier in Karnataka, 29):

| Line | Customer | POS | Taxable | IGST | CGST | SGST | Check |
|---|---|---|---|---|---|---|---|
| 12 | ZZZ Kabini Traders 29ZZZCK2020L1ZW | 29 | 10,000.00 | 1,800.00 | 0.00 | 0.00 | IGST on an intra-State supply: **flag** on 3.1(a).integrated_tax |
| 13 | ZZZ Palar Agencies 33ZZZFP3030M1ZQ | 33 | 5,000.00 | 0.00 | 450.00 | 450.00 | CGST/SGST on an inter-State supply: **flag** on 3.1(a).central_tax and .state_ut_tax |

Source: IGST Act s.7(1) and s.8(1). Lines 2-11 fit their place of supply (the SEZ line 5 carries
no tax) and are never flagged.

**Rulings a CA must give:** whether a note against an invoice of an earlier return period needs
anything beyond s.34 timing (e.g. the s.34(2) proviso on incidence passed on), and whether a
place-of-supply mismatch leaves the 3.1(a) figure computed with the flag or makes it unknown (the
test pins only the flag).

## ISS-0069: two sales registers for one month (added 2026-12-31)

The golden sales register and the same file with CRLF line endings; or its lines 2-5 and 6-11 as two files.
Table 3.1 is **unknown** in both cases, both files are named, and 4(A)(5) is the golden one. That is today's
rule, kept until one for adding up sales registers has golden cases of its own.

## Judgements a CA must confirm

1. 4(A)(5) claims only ITC on which the books and GSTR-2B agree exactly; the portal would
   auto-populate all of GSTR-2B (77,224.21). The preparer may decide otherwise; Lodgr flags it.
2. The B2C summary row (line 4) is one register line for many walk-in sales; 3.1(a) includes it.
3. The SEZ supply under LUT goes in 3.1(b) with taxable value only.
