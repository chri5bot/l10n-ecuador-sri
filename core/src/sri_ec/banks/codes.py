"""Financial institution codes used in the bank code column of the payment file.

Source: the "Código de instituciones financieras" list, anexo 2 of the Banco Pichincha
mass payment guide. Only the main banks
are listed; cooperatives disagree across bank lists, so they are left to the user.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Bank:
    code: str
    name: str


BANK_CODES: dict[str, Bank] = {
    "pichincha": Bank("10", "BANCO PICHINCHA C.A."),
    "guayaquil": Bank("17", "BANCO DE GUAYAQUIL S.A"),
    "pacifico": Bank("30", "BANCO DEL PACIFICO"),
    "internacional": Bank("32", "BANCO INTERNACIONAL"),
    "produbanco": Bank("36", "PRODUBANCO / PROMERICA"),
    "bolivariano": Bank("37", "BANCO BOLIVARIANO"),
    "bgr": Bank("42", "BANCO GENERAL RUMINAHUI S.A."),
}
