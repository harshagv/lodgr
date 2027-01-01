# Golden dataset: in-gstr3b-2026q2

checked_by: null
checked_on: null

Status: **awaiting sign-off by a practising CA.** Team 1 built the documents and worked out every expected figure by hand on
2027-01-02 (arithmetic below). Until a named CA with membership number sets `checked_by` and `checked_on`, treat every expected
figure as unverified.

**It belongs to a proposal that nobody has decided yet** (ISS-0138; `tests/scenarios/in/test_quarterly_gstr2b_in.py`): that one
GSTR-2B is enough for a client that files GSTR-3B by the quarter.

## What it models

One synthetic CA firm (`firm-returns-quarter-in`) and the client of `in-gstr3b-2026-09`, **ZZZ Narmada Hardware Supplies** (Karnataka,
GSTIN `29ZZZFN4321K1ZH`), here as `in-qrmp-narmada`: its profile has `gst_scheme` `qrmp`. It files one **GSTR-3B for July to September 2026**,
the second quarter of FY 2026-27, and the portal has made one GSTR-2B for it.

| File | Used for | Origin |
|---|---|---|
| `documents/purchase_register_2026q2.csv` | Table 4(A)(5) | lines 2 to 7 are new, lines 8 to 14 are the seven rows of `in-reco-2026q2/documents/purchase_register_2026-09.csv` |
| `documents/gstr2b_092026_quarter.json` | Table 4(A)(5) | `b2b/0` to `b2b/3` and `cdnr/0` are new, the rest is what `in-reco-2026q2/documents/gstr2b_092026.json` has |
| `in-gstr3b-2026-09/documents/sales_register_2026-09.csv` | Table 3.1 | **reused**, unchanged |

All identifiers are synthetic: `ZZZ` PAN prefix with a valid GSTN check character, invented names. Layouts as in `in-reco-2026q2`.

**What no source shows: what such a file calls its period.** `data.rtnprd` is `092026` here, as GSTN has the GSTR-2B of a quarter opened by
choosing its last month. Team 1 has not seen a real one (the module's docstring has the sources). `gendt` is the 14th of October,
the day on which the portal makes it. `supprd` is the period in which the supplier reported and `supfildt` the day on which they did: in August for
July's, in September for August's. No rule looks at these two.

## The match for July to September 2026 (`expected/gstr2b_itc.json`)

ITC = IGST + CGST + SGST + cess. Results and signs as in `in-reco-2026q2` section 2.

| Document | Register (line) | GSTR-2B (pointer below `/data/docdata/`) | Result | ITC |
|---|---|---|---|---|
| SS/26-27/0211, 6 July, ZZZ Steel Traders | 80,000.00, CGST 7,200.00, SGST 7,200.00 (2) | same (`b2b/0/inv/0`) | matched | 14,400.00 |
| MT-7412, 17 July, ZZZ Machine Tools | 1,20,000.00, IGST 21,600.00 (3) | same (`b2b/1/inv/0`) | matched | 21,600.00 |
| HF-2026-061, 30 July, ZZZ Hosur Fasteners | 20,000.00, CGST 1,800.00, SGST 1,800.00 (4) | same, reported for August (`b2b/2/inv/0`) | matched | 3,600.00 |
| SS/26-27/0302, 11 August, ZZZ Steel Traders | 50,000.00, CGST 4,500.00, SGST 4,500.00 (5) | same (`b2b/3/inv/0`) | matched | 9,000.00 |
| SS/CN/0021 credit note, 21 August, ZZZ Steel Traders | 5,000.00, CGST 450.00, SGST 450.00 (6) | same (`cdnr/0/nt/0`) | matched credit note | **-900.00** |
| KP/0788, 25 August, ZZZ Kanchi Packaging | 40,000.00, IGST 7,200.00 (7) | absent | **missing_in_gstr2b** | 7,200.00 on hold |
| SS/26-27/0451, 5 September | (8) | `b2b/4/inv/0` | matched | 18,000.00 |
| MT-7781, 8 September | (9) | `b2b/5/inv/0` | matched | 45,000.00 |
| KP/0915, 12 September | (10) | `b2b/6/inv/0` | **amount_mismatch** | 2B - books = 162.00; 2,222.21 on hold |
| YD/26/3344, 18 September | (11) | `b2b/9/inv/0` | matched | 1,400.00 |
| SS/CN/0032 credit note, 20 September | (12) | `cdnr/1/nt/0` | matched credit note | **-1,800.00** |
| MT-7802, 22 September | (13) | `b2b/8/inv/0` | **gstin_mismatch** | 10,800.00 on hold |
| HF-2026-118, 28 September | (14) | absent | **missing_in_gstr2b** | 7,200.00 on hold |
| VL/889, 15 September | absent | `b2b/7/inv/0` | **missing_in_register** | 1,440.00 |

The eight documents of September have the amounts and results that they have in `in-reco-2026q2`.

Totals (IGST / CGST / SGST / cess / total):

- Register ITC: IGST 21,600.00 + 7,200.00 + 59,422.21 (September) = 88,222.21; CGST = SGST 7,200.00 + 1,800.00 + 4,500.00 - 450.00 + 11,700.00 =
  24,750.00. 88,222.21 / 24,750.00 / 24,750.00 / 0.00 / **1,37,722.21**.
- GSTR-2B ITC: IGST 21,600.00 + 48,784.21 = 70,384.21; CGST = SGST 13,050.00 + 14,220.00 = 27,270.00.
  70,384.21 / 27,270.00 / 27,270.00 / 0.00 / **1,24,924.21**.
- Eligible ITC: 14,400.00 + 21,600.00 + 3,600.00 + 9,000.00 - 900.00 = 47,700.00 of July and August, and 62,600.00 of September.
  68,000.00 / 21,150.00 / 21,150.00 / 0.00 / **1,10,300.00**.
- On hold: 7,200.00 + 2,222.21 + 10,800.00 + 7,200.00. 20,222.21 / 3,600.00 / 3,600.00 / 0.00 / **27,422.21**.

**What is said of it.** Of documents with tax that are dated in July or August GSTR-2B has five and the books have six, so it has at least half: one
finding `one_gstr2b_for_the_quarter` with `in_gstr2b` 5 and `in_books` 6, and the same as a note of the return.

## The return for July to September 2026 (`expected/gstr3b_draft.json`)

- **3.1(a)** lines 2, 3, 4, 6 and 10 of the sales register. The four of September come to 4,89,237.68 / 33,390.09 / 27,336.35 / 27,336.35
  (`in-gstr3b-2026-09`), and line 10 of 30 August has 50,000.00 / 0.00 / 4,500.00 / 4,500.00: **5,39,237.68 / 33,390.09 / 31,836.35 / 31,836.35**,
  cess 0.00. Line 11 is of October.
- **3.1(b)** 3,10,000.00, **3.1(c)** 16,500.00, **3.1(e)** 7,250.00, as in September alone; taxes 0.00.
- **4(A)(5)** the eligible ITC above: **68,000.00 / 21,150.00 / 21,150.00 / 0.00**. Lineage: the nine matched pairs, register lines 2, 3, 4, 5, 6, 8, 9, 11
  and 12 and their documents in GSTR-2B.

## Variants

The tests make them from copies of the two documents. "x of y" is how many documents with tax of the first two months GSTR-2B and the books
have. The client files by the quarter unless it says otherwise.

| | What is there | Result |
|---|---|---|
| Q1 | the files above | 5 of 6; 1,10,300.00 |
| Q2 | the same with every date three months earlier, three months later or six months earlier (January to March 2026), and the GSTR-2B for the last of them | 5 of 6; 1,10,300.00 |
| Q3 | the same for August and September only, and for April to September; and dated in May, June and July, for these three | no quarter: no figure |
| Q4 | the GSTR-2B names 29ZZZCT7007G1ZL | no figure |
| Q5 | the GSTR-2B has the period 072026 | no figure: September's is missing |
| Q6 | no profile; then one with `gst_scheme` `monthly`; then `qrmp` | no figure, and both summaries name 07/2026, 08/2026 and `qrmp`; the same; 1,10,300.00 |
| Q7 | no GSTR-2B | no figure, and both summaries ask for 09/2026 only |
| Q8 | the GSTR-2B of September alone, `in-reco-2026q2/documents/gstr2b_092026.json` | 0 of 6: no figure. It would be 62,600.00, which is 47,700.00 too little |
| Q9 | of July and August GSTR-2B has SS/26-27/0211 and SS/CN/0021, besides SS/26-27/0212 of 7 July without tax and MT-7399 of 28 June | 2 of 6: no figure |
| Q10 | of July and August GSTR-2B has SS/26-27/0211, SS/26-27/0302 and SS/CN/0021 | 3 of 6: 62,600.00 + 14,400.00 + 9,000.00 - 900.00 = **85,100.00**, and 1,37,722.21 - 85,100.00 = 52,622.21 on hold |
| Q11 | as Q10. KP/0788 is on two lines, 25,000.00 with 4,500.00 and 15,000.00 with 2,700.00; the books have SS/26-27/0303 of 12 August without tax as well; the register is there twice, the second time with other line ends | 3 of 6; 85,100.00 |
| Q12 | as Q10, with `itcavl` "N" for SS/26-27/0302 | 3 of 6; 85,100.00 - 9,000.00 = **76,100.00** |
| Q13 | the register and the GSTR-2B of September, for the quarter | 0 of 0; 62,600.00 |
| Q14 | as Q1, and a GSTR-2B for 072026 with SS/26-27/0211 and MT-7412. Then it is withdrawn; or it names 29ZZZCT7007G1ZL | no figure, and both summaries name 07/2026, which is there, and 08/2026, which lacks. Then 5 of 6 and 1,10,300.00 |
| Q15 | one GSTR-2B for each month: July's of Q14, August's with HF-2026-061, SS/26-27/0302 and SS/CN/0021, and September's of Q8 | the totals of Q1, without the finding and without the note |
| Q16 | the quarter's GSTR-2B has MT-7830 of 28 August as well (10,000.00, IGST 1,800.00). The books have it under 3 October, and SS/26-27/0211 once more under 5 October. In October to December there are two invoices on both sides, SS/26-27/0533 (1,000.00, CGST 90.00, SGST 90.00) and MT-7901 (1,000.00, IGST 180.00) | July to September: a note names MT-7830, booked in 2026-10. October to December: 180.00 / 90.00 / 90.00 / 0.00, and a note names MT-7830, reported in 2026-09, and no other document |
| Q16a | of July and August the GSTR-2B has HF-2026-061 only. The return is for September alone | a note names HF-2026-061, booked in 2026-07, with 3,600.00, as for any client |
| Q17 | as Q1, drafted. Then the GSTR-2B for 072026 of Q14 comes, and one for 102026 | `later_documents` has the one for July. Drafted again, Table 4(A)(5) has no figure |

## Judgements a CA must confirm

- Whether the GSTR-2B that the portal makes for a quarter holds what was reported for all three months, and how the file names its period. GSTN's
  FAQs say the first. Rule 60(7) and (8) of the CGST Rules still speaks of a statement for each month.
- Whether a GSTR-2B with at least half as many documents of the first two months as the books have is enough to claim on, with a note. Half is
  Team 1's number, and no source has one. It does not find a GSTR-2B for September alone where half of those purchases or more are from suppliers
  who report by the quarter themselves.
- Everything that `in-reco-2026q2` and `in-gstr3b-2026-09` leave open for September is open here too: amount and GSTIN mismatches are held in full.
