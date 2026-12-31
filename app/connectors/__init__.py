"""Connector registry.

No connector has been verified against a live account yet, so in production every one refuses.
In demo and test mode a connector talks only to the local simulator (``sim/``), and every response
it returns is marked ``simulated``. Only a human sets ``verified_live=True``, after testing against
a live account.

**Tally** (ISS-0118). Its help says what it answers to a program (https://help.tallysolutions.com/xml-integration/): an
``ENVELOPE`` whose ``HEADER`` has ``VERSION`` and ``STATUS`` (1 if the request was carried out), and no ``TALLYREQUEST`` as in a
request or in a file that a person exports. ``app.reconcile.tally`` reads such an answer by the rules for an uploaded
export. One that failed, or that has no voucher, is never taken for books without an entry: the run is ``unknown``. No
answer of a real Tally has been seen yet. So it is not known in which encoding it comes, whether the words that Tally
reserves stand in it as they do in an exported file, or what it says when the company is not open. Nor is there a client
for it yet: Tally wants an XML request, while the simulator takes a GET and wraps the answer in JSON.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings


class ConnectorNotVerified(RuntimeError):
    """Raised instead of acting when a connector has not been verified against a live account."""


@dataclass(frozen=True)
class ConnectorInfo:
    name: str
    title: str
    kind: str  # lookup | accounting | messaging
    hosts: tuple[str, ...]  # production hosts, listed on the Trust page once verified
    sim_path: str  # where the simulator serves it in demo mode
    verified_live: bool = False


CONNECTORS: dict[str, ConnectorInfo] = {
    c.name: c
    for c in (
        ConnectorInfo("gst_lookup", "GST taxpayer search", "lookup", ("services.gst.gov.in",), "/gst"),
        ConnectorInfo("abn_lookup", "ABN Lookup", "lookup", ("abr.business.gov.au",), "/abn"),
        ConnectorInfo("ato", "ATO (simulated lodgment status)", "lookup", (), "/ato"),
        ConnectorInfo("tally", "Tally (XML/ODBC on the firm's LAN)", "accounting", (), "/tally"),
        ConnectorInfo("zoho_books", "Zoho Books", "accounting", ("www.zohoapis.in",), "/zoho"),
        ConnectorInfo("xero", "Xero", "accounting", ("api.xero.com",), "/xero"),
        ConnectorInfo("myob", "MYOB", "accounting", ("api.myob.com",), "/myob"),
        ConnectorInfo(
            "quickbooks", "QuickBooks Online", "accounting", ("quickbooks.api.intuit.com",), "/quickbooks"
        ),
        ConnectorInfo("email", "Email (IMAP / Microsoft Graph)", "messaging", (), "/email"),
        ConnectorInfo("whatsapp", "WhatsApp Business API", "messaging", ("graph.facebook.com",), "/whatsapp"),
    )
}


class Connector:
    def __init__(self, name: str, settings: Settings) -> None:
        self.info = CONNECTORS[name]
        self.settings = settings

    def base_url(self) -> str:
        if self.settings.is_production:
            if not self.info.verified_live:
                raise ConnectorNotVerified(
                    f"{self.info.title} has not been verified against a live account; refusing to act"
                )
            raise ConnectorNotVerified(f"{self.info.title}: live client not built yet")
        return self.settings.sim_base_url + self.info.sim_path

    def get_json(self, path: str, *, timeout: float = 10.0) -> dict[str, Any]:
        url = self.base_url() + path
        response = httpx.get(url, timeout=timeout, follow_redirects=False)
        response.raise_for_status()
        body: dict[str, Any] = response.json()
        if not self.settings.is_production and body.get("simulated") is not True:
            raise ConnectorNotVerified(f"{url} did not identify itself as the simulator")
        return body
