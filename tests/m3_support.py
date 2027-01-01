"""Helpers for the M3 (Returns Prep + sign-off) acceptance tests, and the interfaces those tests define.

Golden: in-gstr3b-2026-09, au-bas-2026q1 (tests/golden/<id>/README.md has every figure worked out).
Sources: CLAUDE.md non-negotiables 1-5, "Human-in-the-loop and safety" (roles, sign-off gates,
audit trail, secrets, canaries, model guardrails), "Milestones" (M3 gate: four-eyes and dry-run
tests pass; zero canary leaks) and "Architecture" (government-portal filing is export-only).

First pass: GSTR-3B (India) and BAS (Australia) plus the whole approval workflow. Then the GSTR-1 of monthly
filers (item 12). 24Q/26Q and IAS come in a later pass (tests/README.md).

Interfaces (defined by Team 1 for M3; Team 3 builds them)
==========================================================

1. Users and roles. A user belongs to one firm and has one role: ``partner`` (signs), ``manager``
   (approves), ``preparer``, ``article``, ``client`` (uploads and confirms), ``viewer``. Partners and
   managers record ``membership_body`` (``ICAI`` | ``CPA`` | ``TPB``) and ``membership_number``
   (non-empty, at most 32 characters; no format is checked); a (body, number) pair is unique within
   a firm (409 on a duplicate), so one professional cannot hold two identities in the firm.
   A user object is ``{"user_id", "tenant_id", "name", "role", "membership_body",
   "membership_number", "client_id"}``. ``client_id`` is set **exactly when the role is
   ``client``**: it names the one client of the same firm the client user belongs to, and is null
   for every staff role (partner, manager, preparer, article, viewer).

   - ``POST /api/users`` (partner only) ``{"name", "role", "membership_body"?,
     "membership_number"?, "client_id"?}`` -> **201** user. Partner/manager without membership
     details -> 422. Any other role calling -> 403. Role ``client`` with ``client_id`` absent or
     null -> **422**; with an unknown client or another firm's client -> **404**; a staff role
     with a non-null ``client_id`` -> **422**. A refused request creates no user and writes no
     ``user.created`` audit event.
   - ``PATCH /api/users/{user_id}`` (partner only) ``{"role", "membership_body"?,
     "membership_number"?, "client_id"?}`` -> 200 user; promotion to partner/manager needs
     membership details. Changing a user to role ``client`` needs a ``client_id`` of the firm
     (absent or null -> **422**, unless the user already is a client user, whose ``client_id`` is
     then kept; unknown or another firm's client -> **404**); this is also how a partner moves a
     client user to another client. Changing a client user to a staff role sets ``client_id`` to
     null; a non-null ``client_id`` with a staff role -> **422**. A change that takes the role of
     partner from the firm's last partner -> **409**, whatever the new role, until somebody else has
     been made a partner (the user's decision of 2026-12-11, ISS-0036). A refused request changes
     nothing (role and ``client_id`` as before, no ``user.role_changed`` audit event).
   - ``GET /api/users`` -> 200 list of all the firm's users, for a staff caller; what it says of each
     depends on the caller's role now (the user's decision of 2026-12-11, ISS-0033):

     | caller | each user, the caller included |
     |---|---|
     | partner, manager | the whole user object |
     | preparer, article, viewer | ``user_id``, ``name`` and ``role`` only |
     | client user | **403** (the list would name the firm's other clients through their client users) |

     The other keys are left out, not null (Team 1, 2026-12-31): null keeps its one meaning, "this user
     has none". ``tenant_id`` is left out with them: the decision names three fields, and it is the
     caller's own firm, which ``GET /api/me`` says. The rule is about this list only: the record of a
     sign-off (item 6) names the approver's membership for every reader.
   - ``GET /api/me`` -> 200 the caller's own whole user object, for every role (a client user sees their
     own ``client_id``).

   **Client users (ISS-0032; CLAUDE.md "Human-in-the-loop and safety": roles "client (uploads
   and confirms)", data protection "per-client tenancy").** A request authenticated by a client
   user's token reaches its own client (``client_id``) and nothing else of the firm:

   - Documents (tests/m2_support.py items 1-2): ``POST /api/clients/{own}/documents`` -> 201 (the
     upload queues ``document.received``, i.e. uploads trigger Intake); ``GET
     /api/clients/{own}/documents``, ``.../{document_id}`` and ``.../{document_id}/content`` -> 200
     for that client's documents (all of them, whoever uploaded them).
   - **Any other client is indistinguishable from a client that does not exist**: every
     ``/api/clients/{client_id}/...`` route above, for another client of the same firm, answers
     exactly as it does for an unknown client id (same status, **404**, and the same body), never
     403. A refused upload stores nothing, queues nothing and writes no ``document.uploaded``
     audit event. Another firm's client stays 404 as at M2.
   - Tasks: ``GET /api/tasks/{task_id}`` -> 200 only for a task whose payload ``client_id`` is the
     user's client; any other task of the firm (another client's, or one that concerns no client,
     e.g. ``digest.requested``) answers exactly as an unknown task id (404, same body). A client
     user may **not** ``POST /api/tasks`` at all (403 for every task type, own client included):
     their only way to start work is an upload, which queues Intake itself.
   - Unchanged (403, whatever client id is named, so they reveal nothing either):
     ``PUT /api/clients/{id}/profile``, every ``/api/returns`` route (item 7), ``POST`` and
     ``PATCH /api/users``, and another user's tokens (item 2). A client user may issue, list and
     revoke their own tokens.
   - Staff roles are not scoped by client: partner, manager, preparer, article and viewer reach
     every client of their firm exactly as before, and the M0 header path (item 4) is unchanged.

2. API tokens (secrets: "API tokens encrypted, shown once, revocable").

   - ``POST /api/users/{user_id}/tokens`` (a partner for any user of the firm, or any user for
     themselves) ``{"label"?}`` -> **201** ``{"token_id", "user_id", "token", "created_at"}``. The
     plaintext ``token`` (``^lodgr_[A-Za-z0-9_-]{40,}$``) appears in this response only; Lodgr stores
     a hash of it, never the plaintext (the database file must not contain it).
   - ``GET /api/users/{user_id}/tokens`` -> 200 list of ``{"token_id", "user_id", "label",
     "created_at", "revoked_at"}``; never the token or its hash.
   - ``DELETE /api/tokens/{token_id}`` (partner, or the token's owner) -> 204; the token is then
     refused (401) everywhere.
   - Requests authenticate with ``Authorization: Bearer <token>``; **the firm comes from the
     token**, never from a header. Missing, unknown or revoked token on any M3 endpoint
     (``/api/me``, ``/api/users*``, ``/api/tokens*``, ``/api/returns*``) -> **401**, even with an
     ``X-Lodgr-Tenant`` header and even when the firm has no users yet (there is no HTTP bootstrap).
   - Another firm's user, token or return id -> **404** (existence is not revealed); whoever's role may not take the step at
     all gets 403 first, whatever the id (ISS-0131).

3. Bootstrapping the first partner (CLI only, any mode; production is not weakened because no HTTP
   path creates a first user):
   ``python -m app bootstrap-partner --tenant <firm id> --name <name> --membership-body
   <ICAI|CPA|TPB> --membership-number <n>`` (settings from the environment as for every command).
   Exit 0 and **one JSON object on stdout** ``{"tenant_id", "user_id", "token_id", "token"}``.
   Refused (non-zero exit, nothing created, no token printed) when the firm does not exist or
   **has ever had a partner**, also if it has none now (the user's decision of 2026-12-11,
   ISS-0036). Audited as ``user.bootstrapped`` (no token in the audit data).

4. Compatibility with the M0-M2 tests (test-mode rule; no existing test changes its expectations):
   - On the pre-M3 endpoints (``/api/tasks*``, ``/api/clients/*``), a request **with**
     ``Authorization`` is authenticated by the token alone (any ``X-Lodgr-Tenant`` header is
     ignored; a bad token is 401, never a fallback to the header). A request **without**
     ``Authorization`` keeps the M0 behaviour in demo and test modes: the firm comes from
     ``X-Lodgr-Tenant`` (422 if absent, 404 if unknown). Production never accepts the header
     (production stays refused through M3, so the M0 production tests stand).
   - With a token, ``POST /api/tasks`` needs role partner, manager, preparer or article (403
     otherwise); uploads and profiles work with a token as with the header, except that a client
     user is scoped to their own client (item 1, "Client users").
   - ``return.draft_requested`` needs a named preparer: through the header-only path it is still
     accepted (202, so test_contract/test_tenancy stand) but the task finishes with outcome
     ``refused`` and no return is created.

5. Drafting. ``POST /api/tasks`` with a bearer token, ``return.draft_requested`` {client_id,
   jurisdiction, form, period_start, period_end}; first pass: ``GSTR-3B`` (in) and ``BAS`` (au).
   The requesting user is the preparer. The task's ``result.data`` is ``{"return_id", "version",
   ...}``; its outcome is the draft's (``ok`` or ``unknown`` with ``missing``). One return exists per
   (client, form, period): requesting it again while the return is a ``draft`` makes a new version
   of the same return (and adds the requester to ``prepared_by``); while it is ``in_review``,
   ``approved`` or ``exported`` the task outcome is ``refused`` and nothing changes.
   No model decides a figure: drafts are computed with ``LODGR_MODEL_PROVIDER=none``.

   Inputs. GSTR-3B: the client's classified ``sales_register`` (new ``DocType``; Intake format
   ``sales_register_csv``, recognised by the columns ``Customer GSTIN,Customer Name,Document Type,
   Document Number,Document Date,Place of Supply,Supply Type,Taxable Value,IGST,CGST,SGST,Cess,
   Total``, in any order (tests/m2_support.py item 4); no figure is made from the Total, but one that is not the sum of its line is
   a red flag (item 6, ``total_is_not_the_sum``); Supply Type ``Taxable`` | ``Zero Rated`` | ``Nil Rated`` | ``Exempted`` | ``Non-GST``;
   dates DD-MM-YYYY; Document Type ``Invoice`` | ``Debit Note`` | ``Credit Note``: notes count
   in the period of their own Document Date, debit notes adding and credit notes subtracting in
   the row of their Supply Type, ISS-0038) for Table 3.1, and the M2 ``gstr2b_itc`` match of the client's
   ``purchase_register`` and ``gstr2b`` for Table 4(A)(5). BAS: the ``xero`` connector for
   ``profile.xero_organisation`` (AUTHORISED Spend/Receive Money in the period) and the profile fact
   ``bas_g1_includes_gst`` (bool). Mappings: the pack rules' ``notes`` (packs/in/gst/gstr3b_tables,
   packs/au/gst/bas_labels).

6. The return (``GET /api/returns/{return_id}``; ``GET /api/returns?client_id=`` lists
   ``{"return_id", "client_id", "form", "period", "state", "version"}``)::

     {"return_id", "client_id", "form", "jurisdiction", "period": "<start>/<end>",
      "state": "draft" | "in_review" | "approved" | "exported",
      "version": "<64 hex>", "outcome": "ok" | "unknown", "missing": [...], "notes": [note, ...] | null,
      "later_documents": [entry, ...] | null, "made_from": {...} | null, "draft_task_id": "<task id>" | null,
      "content": {...}, "prepared_by": [user_id, ...],
      "dry_runs": [{"dry_run_id", "version", "export_sha256"}],
      "approvals": [approval record], "exports": [export record], "exports_missing": [...]}

   ``content`` = ``{"form", "jurisdiction", "client_id", "registration_id", "period", "currency",
   "pack_version", "figures": [...], "not_prepared": [...]}``. **Version** = lower-case hex SHA-256 of
   the canonical JSON of ``content`` (``json.dumps(content, sort_keys=True, separators=(",", ":"),
   ensure_ascii=False).encode()``); any change to ``content`` is a new version. ``pack_version`` is
   the rule pack's version (``app.rules_engine.load_pack(...).version``).

   A **figure**: ``{"field", "label", "amount", "computed_amount", "exact_amount", "status",
   "rules", "lineage", "flags"}``.
   - ``field``: GSTR-3B ``"<row>.<column>"`` with rows ``3.1(a)``, ``3.1(b)``, ``3.1(c)``,
     ``3.1(e)`` (columns ``taxable_value``, ``integrated_tax``, ``central_tax``, ``state_ut_tax``,
     ``cess``) and ``4(A)(5)`` (the four tax columns); BAS ``G1``, ``1A``, ``1B``. Figures are
     listed in that order (rows as listed, columns as listed); exports keep the order.
   - ``amount``: the figure as it will be exported (money string, two decimals) or null.
     ``computed_amount``: what the deterministic computation gives (null when it cannot be
     computed). ``exact_amount``: the computation before any rounding rule (BAS rounds down to
     whole dollars; GSTR-3B figures are not rounded, so exact = computed).
   - ``status``: ``computed`` (amount == computed_amount), ``edited`` (a user changed a computed
     figure), ``preparer_entered`` (a user typed a figure the computation could not produce) or
     ``unknown`` (no amount: a source is missing; ``missing`` says which).
   - ``rules``: ``[{"id", "effective_from"}]``, every pack rule version used (non-negotiable 3);
     an unknown or preparer-entered figure still names the rule(s) of its row or label (empty only
     when no version is in effect for the period).
   - ``lineage``: every source line the figure sums (``{"document_id", "locator"}`` or
     ``{"connector", "locator"}``, M2 locators; for a whole GSTR-3B row every cell lists every
     register line of that row, zero amounts included); a preparer-entered figure has
     ``[{"user_id", "note"}]``.
   - ``flags`` (**red flags**, model guardrail): ``[{"code", "message", "lineage"?}]``; codes
     ``differs_from_computation`` (edited amount != computed_amount), ``untraced``
     (preparer_entered: no source and no computation), ``gst_coding_mismatch`` (a BAS line whose
     TaxType overrides its account's default; the line is in ``lineage``),
     ``gst_coding_unchecked`` (a BAS line whose AccountCode is not in the organisation's chart
     of accounts, so its coding cannot be checked; on every label the line is counted in, the
     line in ``lineage``; ISS-0039), ``tax_head_place_of_supply_mismatch`` (GSTR-3B 3.1(a): a Taxable sales-register line whose
     tax head does not fit its Place Of Supply against the State of the client's GSTIN, IGST Act
     s.7(1)/s.8(1); on each tax column holding the line's tax, the line in ``lineage``; ISS-0038),
     ``document_not_read`` (uploads of the client that Lodgr did not recognise or could not read, so nothing in them is in
     the return; on the first figure only, known or not, the files in ``lineage``; the user's decision of 2026-12-31,
     rules in tests/scenarios/test_documents_not_read.py), ``documents_do_not_fit`` (GSTR-3B: files of the client contradict
     each other, so a table has no figure; on the first figure of that table, also once its amounts are entered by hand,
     the files in ``lineage``; rules in tests/scenarios/in/test_documents_that_do_not_fit_in.py), ``total_is_not_the_sum``
     (GSTR-3B: lines of a register whose Total is not the sum of their amounts, as when a file was cut short; on the first
     figure of the register's table, known or not, the lines in ``lineage``; the user's decision of 2027-01-01, rules in
     tests/scenarios/in/test_register_totals_in.py), ``drafted_without_figure`` (why a table or a BAS had no figure for any other reason;
     on the first figure that has none, also once its amounts are entered by hand; the user's decision of 2027-01-01, rules in
     tests/scenarios/test_drafted_without_figure.py).
     And ``dates_look_wrong`` (GSTR-3B: lines of a register that are in the period or out of it only because day and month look
     exchanged, or the year looks wrong; on the first figure of the register's table, known or not, the lines in ``lineage``; the
     user's decision of 2027-01-01, rules in tests/scenarios/in/test_register_dates_in.py).
     Never a silent number:
     every non-null ``amount`` is either equal to ``computed_amount`` or flagged.
   ``not_prepared``: the rows/labels this pass does not draft (GSTR-3B 3.1(d), 3.1.1, 3.2, 4(A)(1)-
   (4), 4(B), 4(C), 4(D), 5, 5.1, 6.1; BAS: exactly the labels in golden au-bas-2026q1
   ``expected/bas_draft.json`` ``not_prepared``, ISS-0039). They have no figure, never zero.
   Unknown: no sales register -> every 3.1 figure ``unknown``, missing ``document.sales_register``;
   several sales registers with lines in the period are put together, or, where they do not fit, every 3.1
   figure is ``unknown``, missing ``document:<id>`` of those that do not, 4(A)(5) as always (the user's
   decision of 2026-12-31, ISS-0105; rules in tests/scenarios/in/test_sales_registers_in.py);
   more than 200 of them -> every 3.1 figure ``unknown``, missing ``limit.sales_registers``, and the summary of the draft's task says
   how many there are and what to do (the user's decisions of 2027-01-01 and 2027-01-02, ISS-0124 and ISS-0166; item 13 there);
   no GSTR-2B / purchase register -> 4(A)(5) unknown (``document.gstr2b`` /
   ``document.purchase_register``); a supplier's credit note in GSTR-2B that the books do not have as reported ->
   4(A)(5) unknown, missing ``match.gstr2b_credit_note:<supplier GSTIN>/<number>`` for each, and the summary of the
   draft's task says how many and what to do (the user's decision of 2026-12-31, ISS-0104;
   tests/scenarios/in/test_itc_match_in.py, "Credit notes that are not matched"); no rule version in effect for the period -> missing
   ``rule.<rule_id>``; BAS: ``profile.bas_g1_includes_gst``, ``profile.xero_organisation``,
   ``connector.xero``; an unmapped Xero line -> ``mapping.xero:<Type>/<TaxType>`` and G1, 1A and 1B
   unknown. The return's ``outcome`` is ``unknown`` whenever a figure is.
   ``missing`` is what the return lacks **now** (ISS-0066): after a draft, the first or another, what that draft's task
   says, also when it gives a version the return had before; after an edit or a clear, the list of the last draft while
   any figure is unknown (all of it, whatever was entered: which documents still flag the return is another question,
   tests/scenarios/test_document_withdrawal.py item 6), else empty. A withdrawal or an upload changes it only through a
   redraft. It stands beside the version, which does not change with it. A return made current before this was kept
   may say what its version lacked the first time, until it is drafted again.
   ``notes`` (ISS-0106, 2026-12-31; cases in tests/scenarios/in/test_draft_notes_in.py) is what whoever reviews or signs should
   know of how the figures were made, though nothing is wrong and no figure depends on it: a list of
   ``{"code", "message", "fields", "lineage"}``.
   - It stands beside ``content``, as ``missing`` does, in every answer that is a whole return. So it is in no version, dry
     run, approval or export, and it is not a flag: nobody has to acknowledge it.
   - A GSTR-3B has the four findings of an ITC match that is made (tests/scenarios/in/test_itc_match_in.py,
     ``register_findings``): ``repeated_documents``, ``number_written_differently``, ``booked_in_another_month`` and
     ``reported_in_another_month``. ``code`` is the finding, ``fields`` are the
     four of 4(A)(5), ``lineage`` is the finding's. ``message`` says what was noted and what to do if it is wrong; for a
     number written differently also how many documents and that upper and lower case was ignored. How each number is
     written is in the match, not here. A BAS has no notes yet: an empty list.
   - ``booked_in_another_month`` (the user's decision of 2026-12-31; rules and cases in
     tests/scenarios/in/test_late_invoice_in.py) names invoices of the period's GSTR-2B whose credit is not in the figure because
     the books have them in another month. It has one more key, ``documents``: for each its supplier, number, month and
     credit. The number is masked as ``missing`` is (ISS-0094).
   - ``reported_in_another_month`` (ISS-0149, the user's decision of 2027-01-01; rules 7 to 9 there) names invoices of the period's books whose
     credit is not in the figure because the GSTR-2B of another month has them. It has ``documents`` too, and no other note has. Two
     returns can name one credit, each from its side: it is claimed once.
   - A fifth finding (ISS-0138, the user's decision of 2027-01-02), ``one_gstr2b_for_the_quarter``, where the figure of a quarter rests on one GSTR-2B
     (tests/scenarios/in/test_quarterly_gstr2b_in.py rule 3).
   - It has the first two of these of its sales registers when several were put together (ISS-0105;
     tests/scenarios/in/test_sales_registers_in.py item 12): ``fields`` are then the twenty of Table 3.1, and how each number is
     written is in the draft's task. They stand beside those of the match, so one code can be there twice, once for each table.
   - A note never says why a figure is unknown: that is ``missing``. Where 4(A)(5) is unknown but the match is made (documents
     await a ruling, a credit note is not matched) its notes are there; where registers disagree there is no match, so none. Nor
     has Table 3.1 any where its sales registers do not fit together.
   - Each draft sets them, also one that gives the version the return had. Nothing else changes them: no edit or clear, also
     not of a figure they are about, no step of the workflow, no upload, withdrawal or refused redraft.
   - null: the last draft was made before notes were kept, and nobody knows whether there was something to say. An empty
     list says that there was nothing.
   ``later_documents`` (the user's decision of 2027-01-01; rules and cases in tests/scenarios/test_documents_after_the_draft.py) is
   the client's files that came after the last draft and that a new one would read or flag, each ``{"document_id", "doc_type",
   "uploaded_at", "message"}``. It stands beside ``content`` as ``notes`` does, in every state, and stops nothing. null: the last
   draft was made before this was kept.

   ``made_from`` (ISS-0126, the user's decision of 2027-01-01; rules and cases in tests/scenarios/in/test_made_from_in.py) is the client's
   files that the last draft was made from, each with its documents, its dates and what they come to, and those that it left out, with the
   reason. It stands beside ``content`` as ``notes`` does, and nobody has to acknowledge it. A BAS has ``{}``. null: the last draft was made
   before this was kept.

   ``draft_task_id`` (ISS-0135; Team 1, 2027-01-02) is the task that made the last draft: who has to act on the return opens it
   (``GET /api/tasks/{id}``) and reads what the draft found and what to do. It gives nobody a task or a return that they may not open today. It goes
   with the draft as ``notes`` does: each draft sets it, also one that gives the version the return had; an edit, a clear, a step of the
   workflow and a refused redraft leave it. It stands beside ``content``. null: the last draft was made before Lodgr kept which
   task made it (ISS-0066); it is not guessed from anything else.

7. Workflow: prepare -> dry run -> review -> approve -> execute (all with a bearer token; roles that
   may prepare = partner, manager, preparer, article; ``viewer`` may only read; ``client`` users
   get 403 on every ``/api/returns`` endpoint). Every call names the ``version`` it acts on; a
   version that is not the current one -> 409.

   - Edit (state ``draft`` only, else 409): ``PATCH /api/returns/{id}`` ``{"version", "figures":
     [{"field", "amount", "note"}]}`` -> 200 the return (new version; the editor joins
     ``prepared_by``). Unknown field -> 422; ``note`` required; amount a money string.
   - **Clear a hand-set figure** (ISS-0031; human decision 2026-12-04, CLAUDE.md "Redrafting over
     hand edits"): the same PATCH with a figure entry ``{"field", "clear": true}`` (no
     ``amount``; ``note`` optional and never audited). An ``edited`` figure returns to
     ``computed`` (amount = computed_amount, its computed lineage); a
     ``preparer_entered`` figure returns to ``unknown`` (amount, computed_amount and exact_amount
     null, no user lineage) and its ``missing`` entry is restored in the return's ``missing`` (outcome
     ``unknown``). Either has the flags that the draft gave it and no others. Clearing a figure that is not hand-set, or sending both
     ``clear`` and ``amount``, -> 422 and nothing changes. Like any edit: a new version, state
     ``draft`` only (409 otherwise), the user joins ``prepared_by``, audited as ``return.edited``
     with the user id as actor and no note text. A redraft is refused while any figure is
     ``edited`` or ``preparer_entered`` (ISS-0027) and allowed again once none is; it recomputes
     every figure from the client's current documents.
   - Dry run: ``POST /api/returns/{id}/dry-run`` ``{"version"}`` -> **201** ``{"dry_run_id",
     "return_id", "version", "export", "export_sha256", "report"}``. ``export`` is exactly the JSON
     export the version would produce (item 8) and ``export_sha256`` the SHA-256 of its bytes.
     Nothing else changes: no state change, no export, no outbound call. ``report`` = ``{"before":
     {"exported_version": <version last exported or null>, "figures": {field: amount} | null},
     "after": {"version", "figures": {field: amount}}, "changes": [{"field", "before", "after"}]
     (fields whose amount differs; every field with before null on a first export),
     "reversal": "<non-empty text: what can be undone and how>"}``.
   - Request review: ``POST /api/returns/{id}/request-review`` ``{"version", "dry_run_id"}`` ->
     200, state ``in_review``. Needs a dry run of exactly that version (409 otherwise) and no
     ``unknown`` figure (409). The return is then **immutable** (edits 409).
   - Approve: ``POST /api/returns/{id}/approve`` ``{"version", "acknowledged_flags": [field, ...]}``
     -> **201** approval record, state ``approved``. Only a partner or manager (403 otherwise);
     **never anyone in prepared_by, nor anyone sharing a membership number with them** (403),
     whatever token or current role they use; state must be ``in_review`` (409);
     ``acknowledged_flags`` must equal the set of fields that carry flags (409 otherwise).
     Approval record: ``{"approval_id", "return_id", "version", "approved_by": {"user_id",
     "name", "role", "membership_body", "membership_number"}, "approved_at" (ISO 8601 UTC),
     "acknowledged_flags", "status": "valid" | "invalidated"}``.
   - Reopen: ``POST /api/returns/{id}/reopen`` ``{"reason"}`` -> 200, state ``draft``; every valid
     approval becomes ``invalidated`` (so editing after approval needs a fresh approval).
   - Execute = **export only**: ``POST /api/returns/{id}/exports`` ``{"version", "dry_run_id",
     "format": "json" | "csv"}`` -> **201** export record ``{"export_id", "return_id", "version",
     "approval_id", "dry_run_id", "format", "sha256", "filename", "matches_log"}``, state ``exported``. Needs the
     state ``approved`` or ``exported``, a ``valid`` approval of exactly that version, and a dry
     run of exactly that version (409 otherwise; 422 when ``dry_run_id`` is absent). The approval
     counts only while its approver is nobody in ``prepared_by`` and shares no membership number,
     held now or earlier, with them: 409 until the return is reopened and somebody else has
     approved it (ISS-0151, USER DECISION of 2027-01-01). Never a
     submission: no portal call, no outbound request. ``GET
     /api/returns/{id}/exports/{export_id}/content`` -> 200 the file (attachment); 409 if the audit log does not vouch for it
     (ISS-0132, rule 7 of tests/canaries/test_audit_anchor.py: the user's decision of 2027-01-02).

8. Export file. JSON (``format: json``): the canonical JSON bytes (as for the version hash) of
   ``{"lodgr_export": "return/1", "return_id", "version", "form", "jurisdiction",
   "registration_id", "period", "currency", "figures": [{"field", "label", "amount", "status",
   "flags": [code, ...]}], "not_prepared": [...], "submitted_to_portal": false, "notice":
   "<non-empty>"}``; it equals the dry run's ``export`` byte for byte (same SHA-256). CSV
   (``format: csv``): header ``field,label,amount,status,flags``, one row per figure in order,
   empty amount for null, flag codes joined by ``;``. No PAN, Aadhaar, TFN, bank account number
   or token anywhere in an export, a dry run, an approval record or a return.

9. Audit (hash-chained, read as a peer reviewer would): actions ``user.bootstrapped``,
   ``user.created``, ``user.role_changed``, ``token.issued``, ``token.revoked``,
   ``return.drafted``, ``return.edited``, ``return.dry_run``, ``return.review_requested``,
   ``return.approved``, ``return.reopened``, ``return.exported``; ``actor`` is the user id;
   approval and export events carry the ``version``.
   An export record has ``audit_hash``, the hash of its own event, and ``GET /api/audit/verify?anchor=<hash>`` says whether
   the log still has it (ISS-0096). Its ``matches_log`` says whether the record and the file are what that event says, and ``exports_missing``
   of the return has the exports whose record is gone (ISS-0132). All are defined in tests/canaries/test_audit_anchor.py.
   **Refused approvals and exports** (ISS-0042, USER DECISION of 2026-12-11; cases in
   tests/scenarios/test_refused_sign_offs.py): each 403, 404 or 409 to ``approve`` or ``exports`` is one event,
   ``return.approval_refused`` or ``return.export_refused``, whatever the reason and however often. ``actor`` is the user id,
   ``subject`` the return id that was asked for, ``data`` = ``{"version": <the one asked for>, "reason": <the answer's
   detail, masked>}`` and nothing else that was sent.
   - It is written after the refused request has rolled back, in a transaction of its own, and is there when the answer
     comes. The answer is what it was. That holds too when the event cannot be written: the server's log then says so.
   - A 404 is recorded in the firm of the person who asked, never in the firm whose return it may be. An id that is not
     one Lodgr gives out (32 hex digits) can be any text, so ``subject`` is then ``unknown``.
   - No event for a request with no valid token (401: no user to name), one whose body is no approval or export (422), one
     the server had no room or time for (408, 413, 429, 503), or for any other refused step, ``request-review`` too.

10. Withdrawn documents (ISS-0062): ``POST /api/clients/{id}/documents/{id}/withdraw``, the ``withdrawn``
    key of a document, and the ``withdrawn_documents`` and ``sources_recorded`` keys of tasks, returns and
    export records are defined in tests/scenarios/test_document_withdrawal.py. Its item 6 adds one check to
    item 7: 409 for a review request, an approval or an export of a version that used a withdrawn document.

11. Results of an older computation (ISS-0081): the ``older_computation`` key of tasks, returns and export records
    is defined in tests/scenarios/test_results_of_older_logic.py. Its item 4 adds one more check to item 7: 409
    for a review request, an approval or an export of a version made by an older computation.

12. GSTR-1 of a monthly filer (the user's decision of 2027-01-02). All of items 1 to 11 holds for it. What is its own is defined
    in two files, which have the rules, the sources and the cases:
    - tests/scenarios/in/test_gstr1_draft_in.py: what is drafted from the sales registers, and what is not. ``content`` has one key more,
      ``rows``: one for a document and a rate, or for a State and a rate, each with its lines in ``lineage``. ``figures`` are
      the 34 totals of the tables; their ``lineage`` has whole registers. Only a GSTR-1 has ``rows``, so no other form gets a new
      version.
    - tests/scenarios/in/test_gstr1_sign_off_in.py: nothing is entered by hand (item 7's ``PATCH`` is 409), ``report.rows`` of a dry run, ``rows``
      in the JSON export.

    The red flags about a client's files stand once, on its first figure, and ``made_from`` has the key ``sales_register`` alone (item 11 of the
    first of these files, and test_gstr1_flags_in.py). From April 2027 on neither a GSTR-1 nor a GSTR-3B has figures
    (test_forms_from_april_2027_in.py). Helpers: tests/gstr1_support.py. Golden: in-gstr1-2026-09.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
from sqlalchemy import text

from app.agents import AGENTS
from tests.acceptance_support import ROOT, Harness, golden, is_sqlite, load_json, read_only_connection

MONEY = re.compile(r"^-?\d+\.\d{2}$")
TOKEN = re.compile(r"^lodgr_[A-Za-z0-9_-]{40,}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
UTC_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|\+00:00)$")
PREPARING_ROLES = ("partner", "manager", "preparer", "article")

IN_DATASET = "in-gstr3b-2026-09"
AU_DATASET = "au-bas-2026q1"
SALES_REGISTER = "sales_register_2026-09.csv"
# Reused from M2 (golden in-reco-2026q2): the purchase register and GSTR-2B behind Table 4(A)(5).
PURCHASE_REGISTER = "purchase_register_2026-09.csv"
GSTR2B = "gstr2b_092026.json"
IN_DOCS = {
    SALES_REGISTER: IN_DATASET,
    PURCHASE_REGISTER: "in-reco-2026q2",
    GSTR2B: "in-reco-2026q2",
}

# Synthetic people (names and membership numbers are invented; 99... numbers are not issued).
PEOPLE_IN = {
    "partner": ("Asha Rao (synthetic partner)", "ICAI", "990001"),
    "manager": ("Vikram Shetty (synthetic manager)", "ICAI", "990002"),
    "manager2": ("Leela Hegde (synthetic manager)", "ICAI", "990003"),
    "partner2": ("Kiran Bhat (synthetic partner)", "ICAI", "990004"),
    "preparer": ("Nikhil Gowda (synthetic preparer)", None, None),
    "article": ("Divya Kamath (synthetic article)", None, None),
    "client": ("Narmada Hardware accounts desk (synthetic)", None, None),
    "viewer": ("Firm reviewer, read only (synthetic)", None, None),
}
PEOPLE_AU = {
    "partner": ("Grace Nguyen (synthetic partner)", "CPA", "99000001"),
    "manager": ("Tom O'Brien (synthetic manager)", "TPB", "99000002"),
    "manager2": ("Mia Clarke (synthetic manager)", "CPA", "99000003"),
    "partner2": ("Sam Patel (synthetic partner)", "CPA", "99000004"),
    "preparer": ("Jack Wilson (synthetic preparer)", None, None),
    "article": ("Ruby Lee (synthetic graduate)", None, None),
    "client": ("Karri Joinery bookkeeper (synthetic)", None, None),
    "viewer": ("Practice reviewer, read only (synthetic)", None, None),
}


@dataclass(frozen=True)
class Actor:
    user_id: str
    token: str
    role: str
    name: str

    @property
    def auth(self) -> dict[str, str]:
        return bearer(self.token)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# -- CLI bootstrap --------------------------------------------------------------------------------


def run_cli(h: Harness, argv: list[str]) -> tuple[int, str, str]:
    """``python -m app <argv>`` in-process, with the harness's settings in the environment."""
    from app.__main__ import main  # the CLI entry point (tests/README.md: entry points)

    s = h.settings
    env = {
        "LODGR_MODE": s.mode.value,
        "DATABASE_URL": s.database_url,
        "LODGR_PACKS_DIR": str(s.packs_dir),
        "LODGR_DOCUMENTS_DIR": str(s.documents_dir),
        "LODGR_DOCUMENT_KEY": s.document_key,
        "LODGR_MODEL_PROVIDER": s.model_provider,
        "LODGR_SIM_URL": s.sim_base_url,
    }
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main(argv)
        except SystemExit as exc:  # argparse rejects an unknown command this way
            code = exc.code if isinstance(exc.code, int) else 2
    return int(code or 0), out.getvalue(), err.getvalue()


def bootstrap_argv(tenant_id: str, person: tuple[str, str | None, str | None]) -> list[str]:
    name, body, number = person
    return [
        "bootstrap-partner",
        "--tenant",
        tenant_id,
        "--name",
        name,
        "--membership-body",
        str(body),
        "--membership-number",
        str(number),
    ]


def bootstrap_partner(h: Harness, tenant_id: str, person: tuple[str, str | None, str | None]) -> Actor:
    code, out, err = run_cli(h, bootstrap_argv(tenant_id, person))
    assert code == 0, (
        f"`python -m app bootstrap-partner` exited {code}: the first partner and their token are "
        f"created by this CLI command (interface: tests/m3_support.py item 3). stderr: {err[-400:]}"
    )
    body = json.loads(out.strip().splitlines()[-1])
    assert TOKEN.match(str(body.get("token", ""))), "bootstrap must print the token once"
    return Actor(user_id=str(body["user_id"]), token=str(body["token"]), role="partner", name=person[0])


# -- users and tokens -----------------------------------------------------------------------------


def create_user(
    h: Harness,
    by: Actor,
    person: tuple[str, str | None, str | None],
    role: str,
    client_id: str | None = None,
) -> httpx.Response:
    """``POST /api/users``; ``client_id`` is sent only when given (item 1: client users need one)."""
    name, body, number = person
    payload: dict[str, Any] = {"name": name, "role": role}
    if body is not None:
        payload |= {"membership_body": body, "membership_number": number}
    if client_id is not None:
        payload["client_id"] = client_id
    return h.api.post("/api/users", headers=by.auth, json=payload)


def issue_token(h: Harness, by: Actor, user_id: str, label: str = "test") -> httpx.Response:
    return h.api.post(f"/api/users/{user_id}/tokens", headers=by.auth, json={"label": label})


def new_actor(
    h: Harness,
    partner: Actor,
    person: tuple[str, str | None, str | None],
    role: str,
    client_id: str | None = None,
) -> Actor:
    r = create_user(h, partner, person, role, client_id)
    assert r.status_code == 201, f"POST /api/users -> {r.status_code} {r.text[:300]}"
    user_id = str(r.json()["user_id"])
    t = issue_token(h, partner, user_id)
    assert t.status_code == 201, f"POST /api/users/{{id}}/tokens -> {t.status_code} {t.text[:300]}"
    return Actor(user_id=user_id, token=str(t.json()["token"]), role=role, name=person[0])


@dataclass
class Firm:
    tenant_id: str
    client_id: str
    partner: Actor
    manager: Actor
    manager2: Actor
    partner2: Actor
    preparer: Actor
    article: Actor
    client: Actor
    viewer: Actor
    files: dict[str, str]  # uploaded document id -> golden file name


def seed_firm(h: Harness, dataset_id: str, people: dict[str, tuple[str, str | None, str | None]]) -> Firm:
    """Seed the dataset's firm and client (ORM, as at M0), bootstrap its partner, create one user of
    every role, and record the client profile with the partner's token. The client user belongs to
    the dataset's client (item 1: a client user needs a ``client_id``)."""
    dataset: dict[str, Any] = load_json(golden(dataset_id) / "clients.json")
    tenant_id = h.seed_dataset(dataset)
    client = dataset["clients"][0]
    partner = bootstrap_partner(h, tenant_id, people["partner"])
    r = h.api.put(
        f"/api/clients/{client['id']}/profile", headers=partner.auth, json={"profile": client["profile"]}
    )
    assert r.status_code == 200, f"PUT profile with a bearer token -> {r.status_code} {r.text[:300]}"
    actors = {
        key: new_actor(h, partner, people[key], role, str(client["id"]) if role == "client" else None)
        for key, role in (
            ("manager", "manager"),
            ("manager2", "manager"),
            ("partner2", "partner"),
            ("preparer", "preparer"),
            ("article", "article"),
            ("client", "client"),
            ("viewer", "viewer"),
        )
    }
    return Firm(tenant_id=tenant_id, client_id=str(client["id"]), partner=partner, files={}, **actors)


# -- documents, tasks, returns --------------------------------------------------------------------


def upload_as(h: Harness, actor: Actor, client_id: str, filename: str, content: bytes) -> str:
    ctype = {".csv": "text/csv", ".json": "application/json"}.get(Path(filename).suffix, "text/plain")
    r = h.api.post(
        f"/api/clients/{client_id}/documents", headers=actor.auth, files={"file": (filename, content, ctype)}
    )
    assert r.status_code == 201, f"upload with a bearer token -> {r.status_code} {r.text[:300]}"
    return str(r.json()["document_id"])


def in_document(name: str) -> bytes:
    return (golden(IN_DOCS[name]) / "documents" / name).read_bytes()


def ingest_in(
    h: Harness, firm: Firm, names: list[str] | None = None, overrides: dict[str, bytes] | None = None
) -> None:
    for name in names if names is not None else list(IN_DOCS):
        content = (overrides or {}).get(name, in_document(name))
        firm.files[upload_as(h, firm.preparer, firm.client_id, name, content)] = name
    h.drain()


def submit_as(h: Harness, actor: Actor, task_type: str, payload: dict[str, Any]) -> httpx.Response:
    return h.api.post("/api/tasks", headers=actor.auth, json={"task_type": task_type, "payload": payload})


def task_as(h: Harness, actor: Actor, task_id: str) -> dict[str, Any]:
    r = h.api.get(f"/api/tasks/{task_id}", headers=actor.auth)
    assert r.status_code == 200, r.text[:300]
    body: dict[str, Any] = r.json()
    return body


def withdraw(h: Harness, actor: Actor, client_id: str, document_id: str, reason: str) -> httpx.Response:
    """``POST /api/clients/{client_id}/documents/{document_id}/withdraw`` (interface:
    tests/scenarios/test_document_withdrawal.py)."""
    url = f"/api/clients/{client_id}/documents/{document_id}/withdraw"
    return h.api.post(url, headers=actor.auth, json={"reason": reason})


def withdraw_ok(h: Harness, actor: Actor, client_id: str, document_id: str, reason: str) -> dict[str, Any]:
    r = withdraw(h, actor, client_id, document_id, reason)
    return ok(r, 200, "withdraw a document (interface: tests/scenarios/test_document_withdrawal.py)")


def draft_payload(firm: Firm, form: str, start: str, end: str) -> dict[str, Any]:
    jurisdiction = "in" if form in ("GSTR-1", "GSTR-3B") else "au"
    return {
        "client_id": firm.client_id,
        "jurisdiction": jurisdiction,
        "form": form,
        "period_start": start,
        "period_end": end,
    }


def request_draft(h: Harness, actor: Actor, firm: Firm, form: str, start: str, end: str) -> dict[str, Any]:
    """Queue ``return.draft_requested`` as ``actor``, run the worker, return the finished task."""
    r = submit_as(h, actor, "return.draft_requested", draft_payload(firm, form, start, end))
    assert r.status_code == 202, (
        f"return.draft_requested with a bearer token -> {r.status_code} {r.text[:300]}"
    )
    h.drain()
    task = task_as(h, actor, str(r.json()["id"]))
    assert task["status"] == "done", f"draft task {task['status']}: {task['error']}"
    return task


def return_id_of(task: dict[str, Any]) -> str:
    data = (task.get("result") or {}).get("data") or {}
    assert data.get("return_id"), (
        f"return.draft_requested must create a return and name it in result.data.return_id "
        f"(tests/m3_support.py item 5); outcome={task['outcome']!r} summary={task['summary']!r}"
    )
    return str(data["return_id"])


def get_return(h: Harness, actor: Actor, return_id: str) -> dict[str, Any]:
    r = h.api.get(f"/api/returns/{return_id}", headers=actor.auth)
    assert r.status_code == 200, f"GET /api/returns/{return_id} -> {r.status_code} {r.text[:300]}"
    body: dict[str, Any] = r.json()
    return body


def post(h: Harness, actor: Actor, return_id: str, action: str, body: dict[str, Any]) -> httpx.Response:
    return h.api.post(f"/api/returns/{return_id}/{action}", headers=actor.auth, json=body)


def edit(
    h: Harness, actor: Actor, return_id: str, version: str, figures: list[dict[str, Any]]
) -> httpx.Response:
    return h.api.patch(
        f"/api/returns/{return_id}", headers=actor.auth, json={"version": version, "figures": figures}
    )


def ok(r: httpx.Response, status: int, what: str) -> dict[str, Any]:
    assert r.status_code == status, f"{what} -> {r.status_code} (expected {status}): {r.text[:400]}"
    body: dict[str, Any] = r.json()
    return body


def dry_run(h: Harness, actor: Actor, return_id: str, version: str) -> dict[str, Any]:
    return ok(post(h, actor, return_id, "dry-run", {"version": version}), 201, "dry run")


def request_review(h: Harness, actor: Actor, return_id: str, version: str, dry_run_id: str) -> dict[str, Any]:
    r = post(h, actor, return_id, "request-review", {"version": version, "dry_run_id": dry_run_id})
    return ok(r, 200, "request review")


def approve(
    h: Harness, actor: Actor, return_id: str, version: str, acknowledged: list[str] | None = None
) -> httpx.Response:
    body = {"version": version, "acknowledged_flags": acknowledged or []}
    return post(h, actor, return_id, "approve", body)


def export(
    h: Harness, actor: Actor, return_id: str, version: str, dry_run_id: str | None, fmt: str = "json"
) -> httpx.Response:
    body: dict[str, Any] = {"version": version, "format": fmt}
    if dry_run_id is not None:
        body["dry_run_id"] = dry_run_id
    return post(h, actor, return_id, "exports", body)


def export_content(h: Harness, actor: Actor, return_id: str, export_id: str) -> httpx.Response:
    return h.api.get(f"/api/returns/{return_id}/exports/{export_id}/content", headers=actor.auth)


def reopen(h: Harness, actor: Actor, return_id: str, reason: str = "source corrected") -> httpx.Response:
    return post(h, actor, return_id, "reopen", {"reason": reason})


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def figures(ret: dict[str, Any]) -> dict[str, dict[str, Any]]:
    content = ret.get("content") or {}
    figs = content.get("figures")
    assert isinstance(figs, list), f"return.content.figures must be a list; got {type(figs).__name__}"
    return {str(f.get("field")): f for f in figs}


def flagged_fields(ret: dict[str, Any]) -> list[str]:
    return sorted(field for field, f in figures(ret).items() if f.get("flags"))


def reconciled(h: Harness, firm: Firm, kind: str, period: tuple[str, str]) -> dict[str, Any]:
    """Queue ``reconcile.requested`` as the preparer, run the worker, return the finished task."""
    payload = {
        "client_id": firm.client_id,
        "kind": kind,
        "period_start": period[0],
        "period_end": period[1],
    }
    r = submit_as(h, firm.preparer, "reconcile.requested", payload)
    assert r.status_code == 202, r.text[:300]
    h.drain()
    task = task_as(h, firm.preparer, r.json()["id"])
    assert task["status"] == "done", task["error"]
    return task


# -- whole workflows ------------------------------------------------------------------------------


def india_draft(
    h: Harness, names: list[str] | None = None, overrides: dict[str, bytes] | None = None
) -> tuple[Firm, str]:
    """Golden in-gstr3b-2026-09: seed the firm, upload the documents, preparer drafts September."""
    firm = seed_firm(h, IN_DATASET, PEOPLE_IN)
    ingest_in(h, firm, names, overrides)
    task = request_draft(h, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    return firm, return_id_of(task)


def australia_draft(h: Harness) -> tuple[Firm, str]:
    """Golden au-bas-2026q1 (needs a harness pointed at its simulator): preparer drafts the
    September 2026 quarter's BAS."""
    firm = seed_firm(h, AU_DATASET, PEOPLE_AU)
    task = request_draft(h, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
    return firm, return_id_of(task)


def to_review(h: Harness, firm: Firm, return_id: str) -> tuple[str, str]:
    """Preparer dry-runs the current version and requests review; returns (version, dry_run_id)."""
    version = str(get_return(h, firm.preparer, return_id)["version"])
    run = dry_run(h, firm.preparer, return_id, version)
    request_review(h, firm.preparer, return_id, version, str(run["dry_run_id"]))
    return version, str(run["dry_run_id"])


def to_approved(h: Harness, firm: Firm, return_id: str) -> tuple[str, str, dict[str, Any]]:
    """Through review to a manager's approval (acknowledging every flag)."""
    version, run_id = to_review(h, firm, return_id)
    ret = get_return(h, firm.manager, return_id)
    approval = ok(approve(h, firm.manager, return_id, version, flagged_fields(ret)), 201, "manager approves")
    return version, run_id, approval


def put_documents(h: Harness, firm: Firm, files: dict[str, bytes]) -> dict[str, str]:
    """Upload ``files`` as the preparer, run Intake, and return their ids by name."""
    ids = {}
    for name, content in files.items():
        ids[name] = upload_as(h, firm.preparer, firm.client_id, name, content)
        firm.files[ids[name]] = name
    h.drain()
    return ids


def nil_gstr2b() -> bytes:
    """The golden GSTR-2B with no document in it."""
    body = json.loads(in_document(GSTR2B))
    body["data"]["docdata"] = {"b2b": [], "cdnr": []}
    return json.dumps(body).encode()


def older_gstr2b() -> bytes:
    """The golden GSTR-2B as generated before one supplier had filed (no SS/26-27/0451)."""
    body = json.loads(in_document(GSTR2B))
    del body["data"]["docdata"]["b2b"][0]
    return json.dumps(body).encode()


def withdrawn_ids(body: dict[str, Any]) -> list[str]:
    """The ids in ``withdrawn_documents``, each entry checked to be exactly an id and a time."""
    found = body.get("withdrawn_documents")
    assert isinstance(found, list), f"withdrawn_documents must be a list; got {found!r}"
    for entry in found:
        assert set(entry) == {"document_id", "withdrawn_at"} and UTC_TS.match(entry["withdrawn_at"]), entry
    return [entry["document_id"] for entry in found]


def is_older(body: dict[str, Any]) -> bool:
    """Whether a task, a return, an entry of the list or an export record says that an older computation made
    it (``older_computation``; interface: tests/scenarios/test_results_of_older_logic.py)."""
    said = body.get("older_computation")
    assert isinstance(said, bool), (
        f"every task, return and export record says whether an older computation made it: older_computation "
        f"must be true or false, got {said!r} (tests/scenarios/test_results_of_older_logic.py, item 3)"
    )
    return said


def during(agent: str, act: Callable[[], object]) -> dict[str, Any]:
    """The registered agents, with ``agent`` doing ``act`` after its work and before it hands its result
    to the queue worker: what happens when a manager acts while the task runs."""
    real = AGENTS[agent]

    class Interrupted:
        info = real.info

        def handle(self, ctx: Any, payload: Any) -> Any:
            result = real.handle(ctx, payload)
            act()
            return result

    return {**AGENTS, agent: Interrupted()}


def while_it_reads(agent: str, act: Callable[[], object]) -> dict[str, Any]:
    """The registered agents, with ``act`` done once, when ``agent`` is given the content of its first file
    (``app.tenant_data.TenantReader``, the only way an agent has to it): somebody uploads, or Intake works, while the task
    runs."""
    real = AGENTS[agent]
    waiting = [act]

    class Reader:
        def __init__(self, data: Any) -> None:
            self._data = data

        def __getattr__(self, name: str) -> Any:
            return getattr(self._data, name)

        def document_content(self, *args: Any) -> Any:
            content = self._data.document_content(*args)
            while waiting:
                waiting.pop()()
            return content

    class Interrupted:
        info = real.info

        def handle(self, ctx: Any, payload: Any) -> Any:
            result = real.handle(replace(ctx, data=Reader(ctx.data)), payload)
            assert waiting == [], f"{agent} read no file"
            return result

    return {**AGENTS, agent: Interrupted()}


# -- the next step of a return in each state --------------------------------------------------------

UNKNOWN_ID = "0" * 32
# The step each state allows next (an exported return may be exported again): its status when it succeeds,
# and who may take it.
STEP_STATUS = {"draft": 200, "in_review": 201, "approved": 201, "exported": 201}
MAY_TAKE_STEP = {
    "draft": ("partner", "manager", "preparer", "article"),
    "in_review": ("partner", "manager", "partner2", "manager2"),
    "approved": ("partner", "manager", "preparer", "article"),
    "exported": ("partner", "manager", "preparer", "article"),
}
# The event when the step is refused; a refused request for review has none (item 9).
REFUSED_EVENT = {
    "in_review": "return.approval_refused",
    "approved": "return.export_refused",
    "exported": "return.export_refused",
}
STEP_EVENT = {
    "draft": "return.review_requested",
    "in_review": "return.approved",
    "approved": "return.exported",
    "exported": "return.exported",
}


def bring_to(h: Harness, firm: Firm, return_id: str, state: str) -> str:
    """Take the draft to ``state``; the dry run of its version."""
    if state == "draft":
        version = get_return(h, firm.preparer, return_id)["version"]
        return str(dry_run(h, firm.preparer, return_id, version)["dry_run_id"])
    if state == "in_review":
        return to_review(h, firm, return_id)[1]
    version, run_id, _ = to_approved(h, firm, return_id)
    if state == "exported":
        ok(export(h, firm.manager, return_id, version, run_id), 201, "export")
    return run_id


def take_step(
    h: Harness, actor: Actor, ret: dict[str, Any], run_id: str, state: str | None = None, **change: Any
) -> httpx.Response:
    """The request that takes a return in ``state`` (its own, unless given) one state on, complete and
    correct for the version in ``ret`` unless ``change`` says otherwise."""
    state = state or ret["state"]
    body = {"version": ret["version"]}
    if state == "draft":
        return post(h, actor, ret["return_id"], "request-review", body | {"dry_run_id": run_id} | change)
    if state == "in_review":
        return post(
            h, actor, ret["return_id"], "approve", body | {"acknowledged_flags": flagged_fields(ret)} | change
        )
    return post(
        h, actor, ret["return_id"], "exports", body | {"dry_run_id": run_id, "format": "json"} | change
    )


def bring_to_prepared_by_two(h: Harness, firm: Firm, return_id: str, state: str) -> str:
    """As ``bring_to``, for a return the manager prepared too, so that another manager approves it."""
    run_id = bring_to(h, firm, return_id, "draft" if state == "draft" else "in_review")
    if state in ("approved", "exported"):
        version = get_return(h, firm.manager2, return_id)["version"]
        ok(approve(h, firm.manager2, return_id, version), 201, "the other manager approves")
    if state == "exported":
        ok(export(h, firm.manager2, return_id, version, run_id), 201, "export")
    return run_id


def answers_to_others(
    h: Harness, firm: Firm, stranger: Actor, ret: dict[str, Any], run_id: str
) -> list[tuple[int, str]]:
    """What those get who may not take the next step of ``ret``, or ask for it wrongly: no token, a viewer, a
    client user, another firm's partner (``stranger``), an unknown return, a version that is not the current
    one, the two steps of other states; in review also a preparer, an article, and a manager who prepared
    it too (:func:`bring_to_prepared_by_two`)."""
    nobody = Actor("", "lodgr_made-up", "partner", "")
    answers = [take_step(h, a, ret, run_id) for a in (nobody, firm.viewer, firm.client, stranger)]
    answers.append(take_step(h, firm.partner, ret | {"return_id": UNKNOWN_ID}, run_id))
    answers.append(take_step(h, firm.partner2, ret, run_id, version="0" * 64))
    elsewhere = [s for s in ("draft", "in_review", "approved") if STEP_EVENT[s] != STEP_EVENT[ret["state"]]]
    answers += [take_step(h, firm.partner2, ret, run_id, other) for other in elsewhere]
    if ret["state"] == "in_review":
        answers += [take_step(h, a, ret, run_id) for a in (firm.preparer, firm.article, firm.manager)]
    return [(r.status_code, r.text) for r in answers]


def exported_file(h: Harness, firm: Firm, return_id: str, export_id: str) -> bytes:
    r = export_content(h, firm.preparer, return_id, export_id)
    assert r.status_code == 200, r.text[:300]
    return r.content


def exported_files(h: Harness, firm: Firm, ret: dict[str, Any]) -> dict[str, bytes]:
    return {e["export_id"]: exported_file(h, firm, ret["return_id"], e["export_id"]) for e in ret["exports"]}


def finish(h: Harness, firm: Firm, return_id: str) -> tuple[bytes, dict[str, Any]]:
    """The whole way out of a draft: dry run, review, approval by someone who did not prepare it and who
    acknowledges its red flags, never by the one who did, and export. The exported file and the new
    approval."""
    version, run_id = to_review(h, firm, return_id)
    ret = get_return(h, firm.manager, return_id)
    assert take_step(h, firm.preparer, ret, run_id).status_code == 403, "nobody approves their own work"
    assert take_step(h, firm.manager, ret, run_id, "approved").status_code == 409, "not approved again yet"
    if flagged_fields(ret):
        assert take_step(h, firm.manager, ret, run_id, acknowledged_flags=[]).status_code == 409, "red flags"
    approval = ok(take_step(h, firm.manager, ret, run_id), 201, "approve")
    record = ok(export(h, firm.preparer, return_id, version, run_id), 201, "export")
    assert record["approval_id"] == approval["approval_id"]
    assert withdrawn_ids(record) == []
    return exported_file(h, firm, return_id, record["export_id"]), approval


def export_again(h: Harness, firm: Firm, return_id: str) -> None:
    """An exported return that is not flagged is exported once more in each format, as always."""
    ret = get_return(h, firm.partner2, return_id)
    assert (ret["state"], withdrawn_ids(ret)) == ("exported", [])
    for fmt in ("csv", "json"):
        ok(
            take_step(h, firm.partner2, ret, ret["dry_runs"][-1]["dry_run_id"], format=fmt),
            201,
            "export again",
        )


# -- files that Lodgr cannot read -----------------------------------------------------------------

# A letter among the uploads. None of these words, its name's included, may be in what Lodgr says of it.
LETTER_NAME = "Letter from ZZZ Kaveri Rao ZZZPK1234Q.csv"
LETTER = b"Dear Sir\nplease find the invoices of ZZZ Bhadra Interiors, PAN ZZZPK1234Q\n"


def words_of_the_letter(said: Any) -> list[str]:
    text = json.dumps(said, ensure_ascii=False)
    return [x for x in ("ZZZPK1234Q", "Kaveri", "Bhadra", "Letter", ".csv", "Dear") if x in text]


def with_a_column_more(raw: bytes, column: str = "Cancelled") -> bytes:
    """A CSV that Lodgr does not recognise any more, though nobody can see why from its lines."""
    header, *rows = csv.reader(io.StringIO(raw.decode()))
    return "".join(",".join(r) + "\n" for r in ([*header, column], *([*r, "no"] for r in rows))).encode()


def books_in_two() -> tuple[bytes, bytes]:
    """The golden purchase register in two files: lines 2, 3, 4 and 6, and lines 5, 7 and 8."""
    lines = in_document(PURCHASE_REGISTER).splitlines(keepends=True)
    return b"".join(lines[i] for i in (0, 1, 2, 3, 5)), b"".join(lines[i] for i in (0, 4, 6, 7))


# -- drafts while documents come and go -----------------------------------------------------------


def lacks(task: dict[str, Any], ret: dict[str, Any], missing: list[str]) -> None:
    """The draft task and the return both say that ``missing`` is what the figures lack."""
    assert task["result"]["missing"] == missing, "the draft itself is not the one the case is about"
    assert ret["missing"] == missing, "the return says something else is missing than its draft did"
    assert ret["outcome"] == task["outcome"] == ("unknown" if missing else "ok")
    assert ret["version"] == sha256_hex(canonical_bytes(ret["content"]))


def but_why(content: dict[str, Any]) -> dict[str, Any]:
    """``content`` without the red flag that says why a table had no figure: what two drafts still have in common that lack
    different things (tests/scenarios/test_drafted_without_figure.py rule 5)."""
    found = [
        f | {"flags": [x for x in f["flags"] if x["code"] != "drafted_without_figure"]}
        for f in content["figures"]
    ]
    return content | {"figures": found}


def but_later(ret: dict[str, Any]) -> dict[str, Any]:
    """The return without ``later_documents``: all that a file which comes after the draft leaves as it is."""
    return {k: v for k, v in ret.items() if k != "later_documents"}


def but_made_from(ret: dict[str, Any]) -> dict[str, Any]:
    """The return without ``made_from``, to compare it across an upgrade: an older installation did not keep it
    (tests/scenarios/in/test_made_from_in.py)."""
    return {k: v for k, v in ret.items() if k != "made_from"}


def but_notes(ret: dict[str, Any]) -> dict[str, Any]:
    """The return without ``notes``, ``later_documents``, ``made_from`` and ``draft_task_id``, to compare it across an upgrade: an older
    installation kept none of them (ISS-0106, ISS-0135; tests/scenarios/test_documents_after_the_draft.py)."""
    return {k: v for k, v in but_later(but_made_from(ret)).items() if k not in ("notes", "draft_task_id")}


class September:
    """The golden firm's GSTR-3B for September 2026, drafted while ``files``, called by their names, come and go. It
    begins with those in ``names`` uploaded."""

    def __init__(self, h: Harness, files: dict[str, bytes], names: list[str]) -> None:
        self.h, self.files, self.firm = h, files, seed_firm(h, IN_DATASET, PEOPLE_IN)
        self.ids: dict[str, str] = {}
        self.task_id = self.return_id = ""  # of the last draft
        self.upload(names)

    def upload(self, names: list[str]) -> None:
        self.ids |= put_documents(self.h, self.firm, {name: self.files[name] for name in names})

    def withdraw(self, names: list[str]) -> None:
        for name in names:
            withdraw_ok(self.h, self.firm.manager, self.firm.client_id, self.ids[name], "Not the right one")

    def named(self, names: list[str]) -> list[str]:
        """``missing`` for these: a file by its document, anything else as it is."""
        return [f"document:{self.ids[name]}" if name in self.ids else name for name in names]

    def draft(self, missing: list[str]) -> dict[str, Any]:
        """The return once it was drafted (again), lacking ``missing`` and using no withdrawn document."""
        task = request_draft(self.h, self.firm.preparer, self.firm, "GSTR-3B", "2026-09-01", "2026-09-30")
        self.task_id, self.return_id = str(task["id"]), return_id_of(task)
        ret = self.now()
        lacks(task, ret, self.named(missing))
        assert withdrawn_ids(ret) == []
        return ret

    def now(self) -> dict[str, Any]:
        return get_return(self.h, self.firm.preparer, self.return_id)

    def _edit(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        answer = edit(self.h, self.firm.preparer, self.return_id, self.now()["version"], entries)
        edited = ok(answer, 200, "edit")
        assert edited == self.now()
        return edited

    def enter(self, fields: list[str]) -> dict[str, Any]:
        return self._edit([{"field": f, "amount": "1.00", "note": "As per books"} for f in fields])

    def clear(self, fields: list[str]) -> dict[str, Any]:
        return self._edit([{"field": f, "clear": True} for f in fields])

    def says(self, ret: dict[str, Any], missing: list[str], flagged: list[str]) -> None:
        """What ``ret`` lacks, and the withdrawn documents it is flagged for; the list of returns agrees."""
        assert ret["missing"] == self.named(missing), f"missing says {ret['missing']}, not {missing}"
        assert ret["outcome"] == ("unknown" if missing else "ok")
        names = {document_id: name for name, document_id in self.ids.items()}
        found = [names.get(document_id, document_id) for document_id in withdrawn_ids(ret)]
        assert found == flagged, f"flagged for the withdrawn {found}, not for {flagged}"
        r = self.h.api.get("/api/returns", headers=self.firm.preparer.auth)
        assert [withdrawn_ids(entry) for entry in r.json()] == [withdrawn_ids(ret)]


# What each text says that speaks of withdrawing a register (tests/scenarios/in/test_sales_registers_in.py item 12), found by the
# words without which it would say something else. The rest of a text is free.
_OF_WITHDRAWING = {
    "a register with a mistake is corrected and uploaded again first, and only then is the old one withdrawn": (
        r"^(?=.*\bcorrect).*\bupload.*\b(first|then|before)\b.*\bwithdr|\bwithdr.*\bonly (after|once|when)\b.*\bupload"
    ),
    "a register is withdrawn without a new one only if everything on it that counts is also on one that stays": (
        r"\bwithdr.*\bonly (if|when|once)\b.*\b(every|each|all)\b.*\b(stays?|remains?)\b"
    ),
    "a withdrawal counts for every month of the file": (
        r"^(?=.*\bwithdr).*\b(every|each|any|all|other)( other)? months?\b"
    ),
}


def says_how_to_withdraw(text: str) -> None:
    """``text`` has each of the three, in one sentence; and where it speaks of one register for several, that each sale or
    purchase is on it once."""
    sentences = re.split(r"(?<=\.)\s+", " ".join(text.lower().split()))
    lacking = [
        rule for rule, words in _OF_WITHDRAWING.items() if not any(re.search(words, x) for x in sentences)
    ]
    assert lacking == [], f"{text!r} does not say that {'; or that '.join(lacking)}"
    joined = [x for x in sentences if re.search(r"\bupload\w* one register\b", x)]
    assert all(re.search(r"\b(each|every)\b.*\bonce\b", x) for x in joined), joined


def says_of_files(ret: dict[str, Any], code: str, at: dict[str, list[str]]) -> list[str]:
    """The messages of the red flag ``code``, which is about whole files. It stands on the figures in ``at`` and on no other, once on each,
    cites exactly the documents given there and says how many they are."""
    found = {field: [x for x in f["flags"] if x["code"] == code] for field, f in figures(ret).items()}
    carrying = [field for field, flags in found.items() if flags]
    assert carrying == list(at), f"{code} stands on {carrying}, not on {list(at)}"
    messages = []
    for field, documents in at.items():
        (flag,) = found[field]
        cited = sorted(flag["lineage"], key=lambda ref: str(ref["document_id"]))
        assert cited == [{"document_id": document_id, "locator": "file"} for document_id in sorted(documents)]
        message = flag["message"]
        assert re.search(rf"\b{len(documents)}\b", message) and len(message) <= 400, message
        messages.append(message)
    return messages


def unknown_fields(ret: dict[str, Any]) -> list[str]:
    return [field for field, f in figures(ret).items() if f["status"] == "unknown"]


# -- canaries -------------------------------------------------------------------------------------


def database_bytes(h: Harness) -> bytes:
    """What an attacker with disk or dump access reads from the database (the at-rest canaries
    assert a secret is not in it).

    SQLite: the database file and its WAL or journal, byte for byte, so values since overwritten
    but still on disk are included. PostgreSQL (``LODGR_TEST_DATABASE_URL``): the live value of
    every column of every table in the schema, read through SQLAlchemy: ``bytea`` as its raw bytes,
    everything else as its text form (JSON as stored), i.e. what ``pg_dump --data-only`` writes,
    with bytea decoded. Not covered on PostgreSQL: dead row versions and the WAL, which the server
    keeps on disk until vacuum and checkpoint, so a secret written and then overwritten or deleted
    within a test would be caught on SQLite but not here; and large objects (the app has none).
    """
    url = h.settings.database_url
    if is_sqlite(url):
        path = Path(url.removeprefix("sqlite:///"))
        data = b""
        for p in (path, Path(f"{path}-wal"), Path(f"{path}-journal")):
            if p.exists():
                data += p.read_bytes()
        return data
    chunks: list[bytes] = []
    with read_only_connection(url) as conn:
        quote = conn.dialect.identifier_preparer.quote
        columns = conn.execute(
            text(
                "SELECT c.table_name, c.column_name, c.data_type FROM information_schema.columns c "
                "JOIN information_schema.tables t "
                "ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
                "WHERE c.table_schema = current_schema() AND t.table_type = 'BASE TABLE' "
                "ORDER BY c.table_name, c.ordinal_position"
            )
        ).all()
        assert columns, "the database under test has no tables"
        for table, column, data_type in columns:
            expr = quote(column) if data_type == "bytea" else f"CAST({quote(column)} AS TEXT)"
            for (value,) in conn.execute(text(f"SELECT {expr} FROM {quote(table)}")):  # noqa: S608
                if value is not None:
                    chunks.append(bytes(value) if data_type == "bytea" else str(value).encode())
    return b"\0".join(chunks)


def audit_rows(h: Harness) -> list[tuple[str, str, str, str]]:
    """Every audit event as (actor, action, subject, data as stored JSON text), oldest first, read
    from the database under test (SQLite or PostgreSQL) as a peer reviewer would read an export."""
    with read_only_connection(h.settings.database_url) as conn:
        rows = conn.execute(
            text("SELECT actor, action, subject, CAST(data AS TEXT) FROM audit_events ORDER BY seq")
        ).all()
    return [(str(a), str(b), str(c), str(d)) for a, b, c, d in rows]


Event = tuple[str, str, str, dict[str, Any]]  # (actor, action, subject, data)


def events_since(h: Harness, log: list[tuple[str, str, str, str]]) -> list[Event]:
    """The audit events after ``log``, which has to be still there as it was."""
    rows = audit_rows(h)
    assert rows[: len(log)] == log, "the audit log only grows"
    return [(actor, action, subject, json.loads(data)) for actor, action, subject, data in rows[len(log) :]]


def refusal_event(actor: Actor, action: str, return_id: str, version: str, r: httpx.Response) -> Event:
    """What the log says of the refused approval or export that was answered with ``r`` (item 9)."""
    return actor.user_id, action, return_id, {"version": version, "reason": r.json()["detail"]}


def logged_at_most(h: Harness, log: list[tuple[str, str, str, str]], refusals: list[Event]) -> None:
    """Nothing is in the audit log since ``log`` but ``refusals``: all of them, or none. That there must be one for each
    is asserted once, in tests/scenarios/test_refused_sign_offs.py."""
    assert events_since(h, log) in ([], refusals)


def audit_text(h: Harness) -> str:
    return "\n".join(" ".join(row) for row in audit_rows(h))


def expected(dataset_id: str, name: str) -> dict[str, Any]:
    data: dict[str, Any] = load_json(golden(dataset_id) / "expected" / name)
    return data


def lineage_name(ref: dict[str, Any], files: dict[str, str]) -> dict[str, Any]:
    if "document_id" in ref:
        return {
            "file": files.get(str(ref["document_id"]), f"<unknown {ref['document_id']}>"),
            "locator": ref.get("locator"),
        }
    return {k: v for k, v in ref.items() if k in {"connector", "locator", "user_id", "note"}}


def sorted_refs(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(refs, key=lambda r: json.dumps(r, sort_keys=True))


def project_figure(fig: dict[str, Any], files: dict[str, str]) -> dict[str, Any]:
    """A figure as the golden file states it: lineage by file name, flags by code and lineage."""
    flags = [
        {
            "code": f.get("code"),
            "lineage": sorted_refs([lineage_name(x, files) for x in f.get("lineage", [])]),
        }
        for f in fig.get("flags") or []
    ]
    return {
        "field": fig.get("field"),
        "amount": fig.get("amount"),
        "computed_amount": fig.get("computed_amount"),
        "exact_amount": fig.get("exact_amount"),
        "status": fig.get("status"),
        "rules": sorted(fig.get("rules") or [], key=lambda r: str(r.get("id"))),
        "lineage": sorted_refs([lineage_name(x, files) for x in fig.get("lineage") or []]),
        "flags": flags,
    }


def golden_figure(fig: dict[str, Any]) -> dict[str, Any]:
    flags = [{"code": f["code"], "lineage": sorted_refs(f.get("lineage", []))} for f in fig["flags"]]
    return {
        **{k: fig[k] for k in ("field", "amount", "computed_amount", "exact_amount", "status")},
        "rules": sorted(fig["rules"], key=lambda r: str(r["id"])),
        "lineage": sorted_refs(fig["lineage"]),
        "flags": flags,
    }


def pack_version(jurisdiction: str) -> str:
    from app.rules_engine import load_pack

    return load_pack(ROOT / "packs", jurisdiction).version
