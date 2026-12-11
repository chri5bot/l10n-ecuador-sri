"""Map a host (Odoo) tax to the SRI tax code, percentage code and rate.

Shared by every adapter so both Odoo versions send the same codes:

* IVA: the tax group type decides the ``codigoPorcentaje`` (Tabla 17); a per-tax
  override (``l10n_ec_sri_percentage_code``) can pick another IVA code, e.g. "no objeto"
  (6), "exento" (7) or "diferenciado" (8) on a 0% tax.
* ICE: always needs the per-tax ``l10n_ec_sri_ice_code`` (Tabla 18).
* IRBPNR: fixed code 5001.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sri_ec.catalogs import IVA_TARIFFS, TaxCode

IVA_BY_GROUP = {
    "zero_vat": "0",
    "vat12": "2",
    "vat14": "3",
    "vat15": "4",
    "vat05": "5",
    "not_charged_vat": "6",
    "exempt_vat": "7",
    "vat08": "8",
    "vat13": "10",
}
IRBPNR_CODE = "5001"


class TaxMappingError(ValueError):
    """The tax has no valid SRI equivalent; the message names the tax and the fix.

    ``kind`` (``invalid_iva_code``, ``ice_code_required`` or ``no_equivalent``),
    ``name`` and ``code`` let adapters render a translated message of their own.
    """

    def __init__(self, message, kind, name="", code=""):
        super().__init__(message)
        self.kind = kind
        self.name = name
        self.code = code


@dataclass(frozen=True)
class ResolvedTax:
    code: str
    percentage_code: str
    rate: Decimal


def resolve_tax(
    group_type,
    amount,
    amount_type: str = "percent",
    *,
    percentage_override: str = "",
    ice_code: str = "",
    name: str = "",
) -> ResolvedTax:
    """``ResolvedTax`` of a tax whose group type is ``l10n_ec_type``."""
    amount = Decimal(str(amount))
    as_rate = abs(amount) if amount_type == "percent" else Decimal(0)
    override = (percentage_override or "").strip()
    if group_type in IVA_BY_GROUP:
        code = override or IVA_BY_GROUP[group_type]
        tariff = IVA_TARIFFS.get(code)
        if tariff is None:
            raise TaxMappingError(
                f"Tax {name}: {code} is not an IVA percentage code of the SRI.",
                "invalid_iva_code",
                name,
                code,
            )
        rate = tariff.rate if tariff.rate is not None else as_rate
        return ResolvedTax(TaxCode.IVA.value, code, rate)
    if group_type == "ice":
        code = (ice_code or "").strip()
        if not code:
            raise TaxMappingError(
                f"Tax {name} is an ICE tax: set its SRI ICE code (Tabla 18) in the "
                "field l10n_ec_sri_ice_code of the tax.",
                "ice_code_required",
                name,
            )
        return ResolvedTax(TaxCode.ICE.value, code, as_rate)
    if group_type == "irbpnr":
        return ResolvedTax(TaxCode.IRBPNR.value, IRBPNR_CODE, as_rate)
    raise TaxMappingError(
        f"Tax {name} has no SRI equivalent. Use an Ecuadorian IVA/ICE tax or set its "
        "tax group type.",
        "no_equivalent",
        name,
    )
