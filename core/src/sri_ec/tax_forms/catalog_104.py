"""Form 104 (IVA) catalog.

Every row of Table 1 of the SRI guide "Elaboración del archivo XML o JSON ...
IVA" is a casillero. Rows that sum document lines are listed in ``_GROUPS``
(gross, net, tax); totals have a formula; everything else (counters, carry-overs
from the previous declaration, adjustments, payment) is typed in by the
taxpayer.

Formula evidence (``Source``), strongest first: ``FORM_FORMULA`` when the official
Excel form (formulario 104) prints the formula (cited as
``FORM-104 <cell>``); ``FORM_LAYOUT`` when the layout of the form fixes it (the rows
above a TOTAL row); ``GUIDE`` when an SRI guide or a worked example of the 2017
instructivo states it (429); ``INFERRED`` when only the label suggests it (602), so it
must not be presented as official. 564, 601, 602 and 620 are *suggested* values: manual
casilleros with a default formula, which the taxpayer can type over. 615, 617, 618, 619
and 999 are unpublished and stay manual."""

from __future__ import annotations

from datetime import date

from .model import Casillero, FormCatalog, Kind, LineGroup, Source
from .table1_104 import TABLE_1

# 5 % IVA on construction materials: "desde el mes de abril del 2024" (guide, 425-435).
_FIVE_PERCENT_FROM = date(2024, 4, 1)
_FIVE_PERCENT = ("425", "435", "445", "540", "550", "560")

# (gross, net, tax) of every kind of document line. Sales first, then purchases.
_GROUPS = (
    LineGroup("401", "401", "411", "421"),  # local sales, not fixed assets, 12/15 %
    LineGroup("402", "402", "412", "422"),  # fixed assets sales
    LineGroup("410", "410", "420", "430"),  # variable rate (turismo, casillero 203)
    LineGroup("425", "425", "435", "445"),  # 5 % construction materials
    LineGroup("403", "403", "413"),  # 0 %, no tax credit
    LineGroup("404", "404", "414"),  # 0 %, fixed assets, no tax credit
    LineGroup("405", "405", "415"),  # 0 %, with tax credit
    LineGroup("406", "406", "416"),  # 0 %, fixed assets, with tax credit
    LineGroup("407", "407", "417"),  # exports of goods
    LineGroup("408", "408", "418"),  # exports of services
    LineGroup("431", "431", "441"),  # not subject / exempt
    LineGroup("434", "434", "444", "454"),  # reimbursements as intermediary (info)
    LineGroup("500", "500", "510", "520"),  # purchases with tax credit
    LineGroup("501", "501", "511", "521"),  # fixed assets with tax credit
    LineGroup("530", "530", "533", "534"),  # variable rate, with tax credit
    LineGroup("540", "540", "550", "560"),  # 5 % construction materials
    LineGroup("502", "502", "512", "522"),  # no tax credit
    LineGroup("503", "503", "513", "523"),  # imports of services
    LineGroup("504", "504", "514", "524"),  # imports of goods
    LineGroup("505", "505", "515", "525"),  # imports of fixed assets
    LineGroup("506", "506", "516"),  # imports at 0 %
    LineGroup("507", "507", "517"),  # purchases at 0 %
    LineGroup("508", "508", "518"),  # RISE / negocios populares
    LineGroup("531", "531", "541"),  # not subject
    LineGroup("532", "532", "542"),  # exempt
    LineGroup("535", "535", "545", "555"),  # reimbursements paid (info)
    # IVA withheld by the taxpayer (agente de retención): the amount is the casillero.
    LineGroup("721", tax="721"),
    LineGroup("723", tax="723"),
    LineGroup("725", tax="725"),
    LineGroup("727", tax="727"),
    LineGroup("729", tax="729"),
    LineGroup("731", tax="731"),
    # IVA withheld to the taxpayer by its customers.
    LineGroup("609", tax="609"),
)

_SALES_GROSS = "c401+c402+c410+c425+c403+c404+c405+c406+c407+c408"
_SALES_NET = "c411+c412+c420+c435+c413+c414+c415+c416+c417+c418"
_BUYS_GROSS = "c500+c501+c530+c540+c502+c503+c504+c505+c506+c507+c508"
_BUYS_NET = "c510+c511+c533+c550+c512+c513+c514+c515+c516+c517+c518"

# code -> (formula, source)
_TOTALS = {
    # FORM-104 rows 9-21 / 42-55: the rows above the TOTAL row of the layout.
    "409": (_SALES_GROSS, Source.FORM_LAYOUT),
    "419": (_SALES_NET, Source.FORM_LAYOUT),
    # Instructivo 2017: 421 + 422 (+ adjustments) - 424, see its worked examples.
    "429": ("c421+c422+c430+c445+c423-c424", Source.GUIDE),
    "482": ("c429", Source.FORM_FORMULA),  # I30
    "485": ("c482-c484", Source.FORM_FORMULA),  # I33
    "499": ("c483+c484", Source.FORM_FORMULA),  # I36
    "509": (_BUYS_GROSS, Source.FORM_LAYOUT),
    "519": (_BUYS_NET, Source.FORM_LAYOUT),
    "529": (  # A63; also the Instructivo 2017 examples
        "c520+c521+c534+c560+c523+c524+c525+c526-c527",
        Source.FORM_FORMULA,
    ),
    # I62. The 2026 guide prints this list without 435; the form is newer and wins.
    "563": (
        "ratio(c411+c412+c420+c435+c415+c416+c417+c418, c419)",
        Source.FORM_FORMULA,
    ),
    "699": ("c620+c621", Source.FORM_FORMULA),  # I98
    "799": ("c721+c723+c725+c727+c729+c731", Source.FORM_FORMULA),  # I113
    "801": ("c799-c800-c802", Source.FORM_FORMULA),  # I116
    "859": ("c699+c801", Source.FORM_FORMULA),  # I118
    "902": ("c859-c898", Source.FORM_FORMULA),  # I137
}
# Typed-in casilleros that default to a formula when nothing is typed. 484: with no
# credit sales to defer, all the tax generated is liquidated this month (an assumption,
# no source). The others are the suggested values of the form.
_DEFAULTS = {
    "484": ("c482", None),
    "564": ("c529*c563", Source.FORM_FORMULA),  # A63 "Valor sugerido"
    "601": ("max(c499-c564, 0)", Source.FORM_FORMULA),  # G70
    # G71 prints only the condition (499 - 564 < 0): the magnitude is inferred.
    "602": ("max(c564-c499, 0)", Source.INFERRED),
    "620": (  # E96
        "max(c601-c602-c603-c604-c605-c606-c607-c608-c609+c610+c611+c612+c613+c614, 0)",
        Source.FORM_FORMULA,
    ),
}
# Casilleros of the 2026 form that Table 1 of the guide lacks: (code, label).
_EXTRAS = (
    ("623", "Por procesos de fusión o absorción de sociedades"),
    (
        "492",
        "Fecha de inscripción en el registro mercantil de la escritura de fusión "
        "por absorción",
    ),
    (
        "624",
        "IVA pagado y no compensado, en la adquisición local o importación de bienes "
        "o servicios que se carga al gasto de Impuesto a la Renta",
    ),
    (
        "625",
        "Ajuste del crédito tributario de Impuesto al Valor Agregado pagado en "
        "adquisiciones locales e importaciones de bienes y servicios superior a "
        "cinco (5) años",
    ),
)


def _kinds() -> dict:
    kinds = {}
    for group in _GROUPS:
        for code, kind in (
            (group.gross, Kind.GROSS),
            (group.net, Kind.NET),
            (group.tax, Kind.TAX),
        ):
            if code is not None:
                kinds[code] = kind
    return kinds


def _build() -> FormCatalog:
    kinds = _kinds()
    casilleros = []
    rows = [*TABLE_1, *((code, None, label) for code, label in _EXTRAS)]
    for code, concept, label in rows:
        formula, source = _TOTALS.get(code, (None, None))
        default, default_source = _DEFAULTS.get(code, (None, None))
        kind = Kind.TOTAL if formula else kinds.get(code, Kind.MANUAL)
        casilleros.append(
            Casillero(
                code,
                label,
                concept,
                kind,
                formula=formula,
                source=source or default_source,
                default=default,
                valid_from=_FIVE_PERCENT_FROM if code in _FIVE_PERCENT else None,
            )
        )
    # Odoo Community tags 495 (not in Table 1): kept out of the catalog on purpose.
    return FormCatalog("104", tuple(casilleros), _GROUPS)


FORM_104 = _build()
