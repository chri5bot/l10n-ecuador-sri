"""SRI tax forms 104 (IVA) and 103 (retenciones en la fuente): catalogs and engine."""

from .catalog_103 import FORM_103, casillero_for_code, withholding_line
from .catalog_104 import FORM_104
from .crosscheck import Discrepancy, DiscrepancyKind, cross_check
from .engine import CasilleroValue, CodeTotals, Contribution, FormResult, compute_form
from .model import (
    Casillero,
    FormCatalog,
    Kind,
    LineGroup,
    Source,
    TaxFormError,
    TaxFormLine,
)

__all__ = [
    "Discrepancy",
    "DiscrepancyKind",
    "casillero_for_code",
    "cross_check",
    "withholding_line",
    "FORM_103",
    "FORM_104",
    "CodeTotals",
    "CasilleroValue",
    "Contribution",
    "FormResult",
    "TaxFormLine",
    "compute_form",
    "Casillero",
    "FormCatalog",
    "Kind",
    "LineGroup",
    "Source",
    "TaxFormError",
]
