"""The export document of one exact return version (tests/m3_support.py item 8), built in one place.

A dry run (app.returns.workflow) shows this document and records the SHA-256 of its JSON bytes; the
export step (ISS-0029) must write the bytes from ``build_export`` for the same version, so the file
a human uploads is byte for byte what the dry run showed. Building reads only the stored version:
no clock, no database, no outbound call, so the same version always gives the same bytes.

Execute is export only: ``submitted_to_portal`` is always false and Lodgr never files anything.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from typing import Any

from app.models import ReturnVersion
from app.returns.content import ReturnContent, canonical_json

EXPORT_SCHEMA = "return/1"
CSV_HEADER = ("field", "label", "amount", "status", "flags")
NOTICE = (
    "Prepared by Lodgr for a qualified professional to review and upload. Lodgr has not submitted "
    "this return to any portal. It is not tax or legal advice."
)


@dataclass(frozen=True)
class ReturnExport:
    """The export of one version; ``document`` is the JSON export as plain values."""

    document: dict[str, Any]

    def json_bytes(self) -> bytes:
        """``format: json``: the canonical JSON bytes (as the version hash is taken over)."""
        return canonical_json(self.document).encode("utf-8")

    def csv_bytes(self) -> bytes:
        """``format: csv``: the header, then one row per figure in order; an empty amount for an
        unknown figure; flag codes joined by ``;``."""
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(CSV_HEADER)
        for fig in self.document["figures"]:
            writer.writerow(
                (fig["field"], fig["label"], fig["amount"] or "", fig["status"], ";".join(fig["flags"]))
            )
        return out.getvalue().encode("utf-8")

    @property
    def sha256(self) -> str:
        """The SHA-256 of the JSON bytes: what a dry run records as ``export_sha256``."""
        return hashlib.sha256(self.json_bytes()).hexdigest()


def build_export(return_id: str, version: ReturnVersion) -> ReturnExport:
    """The export of the stored ``version`` of return ``return_id`` (the only export builder)."""
    if version.return_id != return_id:
        raise ValueError("the version belongs to another return")
    content = ReturnContent.model_validate(json.loads(version.content))
    document: dict[str, Any] = {
        "lodgr_export": EXPORT_SCHEMA,
        "return_id": return_id,
        "version": version.version,
        "form": content.form,
        "jurisdiction": content.jurisdiction,
        "registration_id": content.registration_id,
        "period": content.period,
        "currency": content.currency,
        "figures": [
            {
                "field": f.field,
                "label": f.label,
                "amount": f.amount,
                "status": f.status.value,
                "flags": [flag.code.value for flag in f.flags],
            }
            for f in content.figures
        ],
        "not_prepared": list(content.not_prepared),
        "submitted_to_portal": False,
        "notice": NOTICE,
    }
    return ReturnExport(document=document)
