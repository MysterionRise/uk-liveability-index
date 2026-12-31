"""A publisher in maintenance is an outage, not a reshaped file (#219).

uk-air.defra.gov.uk spent the end of October 2026 redirecting every URL to a
"Website Temporarily Unavailable" page that answers 200, so the link resolver searched
the maintenance page for the CSVs, found none and reported the source as broken. A
response that moved to a maintenance path, or a 503, now raises ``InMaintenance``: the
nightly check reports the source as not verified, and a refresh keeps its locked edition
without ``--keep-going``.

A file that arrives whole and lacks a part of its contents is kept out the same way (#528):
``IncompleteEdition`` says what is missing, and the last edition stands.
"""

from urllib.parse import urlsplit

import requests


class InMaintenance(Exception):
    """The publisher answered with a maintenance page or a 503."""


class IncompleteEdition(ValueError):
    """A new edition lacks a part of what it should hold: the last one is the better."""


def outage(e: BaseException) -> InMaintenance | None:
    """``e`` as an outage, or None: a maintenance answer, or the fetch session giving up
    after retrying 503s (its urllib3 Retry raises RetryError before any caller sees the
    503 itself, v0.7.0 release pass)."""
    if isinstance(e, InMaintenance):
        return e
    if isinstance(e, requests.exceptions.RetryError) and "503" in str(e):
        return InMaintenance(f"the server kept answering 503 (service unavailable): {e}")
    return None


def raise_if_maintenance(resp: requests.Response, asked: str) -> None:
    host = urlsplit(asked).netloc or asked
    if resp.status_code == 503:
        raise InMaintenance(f"{host} answered 503 (service unavailable)")
    final = urlsplit(resp.url or asked).path
    if final != urlsplit(asked).path and "maintenance" in final.lower():
        raise InMaintenance(f"{host} is in maintenance (redirected to {final})")
