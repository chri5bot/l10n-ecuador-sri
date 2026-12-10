"""Received supplier vouchers: read them, list their keys, fetch them from the SRI.

Pure Python (no Odoo). Public API, all typed and frozen:

* :func:`parse_received_voucher` reads a supplier voucher XML (bare voucher or the SRI
  ``<autorizacion>`` wrapper with the voucher in CDATA) into a :class:`ReceivedVoucher`.
  Factura 1.0.0, 1.1.0, 2.0.0, 2.1.0; nota de crédito 1.0.0, 1.1.0; nota de débito
  1.0.0. Raises :class:`UnsupportedVoucherError` (unknown root or version) or
  :class:`MalformedVoucherError`, both :class:`ReceivedVoucherError`; never returns a
  partial result. Totals are cross-checked with a 0.01 tolerance and failures are
  listed in ``ReceivedVoucher.discrepancies`` (``is_consistent``).
  A debit note's reasons (``motivos``) become lines of quantity 1.
* :func:`access_keys_from_text` returns the unique, valid access keys found in the text
  of the SRI "comprobantes recibidos" download, whatever its columns.
* :func:`fetch_received` asks the SRI for one access key and returns a
  :class:`FetchResult` whose ``status`` is a :class:`FetchStatus`: authorized (with the
  parsed voucher), not authorized (with the SRI messages), not found, or SRI
  unavailable (``retryable``).
"""

from .fetch import FetchResult, FetchStatus, fetch_received
from .model import (
    MalformedVoucherError,
    ModifiedDocument,
    ReceivedLine,
    ReceivedTax,
    ReceivedTaxTotal,
    ReceivedVoucher,
    ReceivedVoucherError,
    UnsupportedVoucherError,
)
from .parser import parse_received_voucher
from .report import access_keys_from_text

__all__ = [
    "FetchResult",
    "FetchStatus",
    "MalformedVoucherError",
    "ModifiedDocument",
    "ReceivedLine",
    "ReceivedTax",
    "ReceivedTaxTotal",
    "ReceivedVoucher",
    "ReceivedVoucherError",
    "UnsupportedVoucherError",
    "access_keys_from_text",
    "fetch_received",
    "parse_received_voucher",
]
