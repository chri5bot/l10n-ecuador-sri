"""Tests for rules the SRI DIMM Anexos 1.17 / ATS plugin 1.19.0 enforces.

``build_ats`` follows them.
"""

from datetime import date
from decimal import Decimal as D

import pytest
from lxml import etree

from sri_ec.ats import Ats, AtsError, AtsPurchase, AtsSale, build_ats


def _ats(**kw):
    values = {
        "ruc": "1700000027001",
        "legal_name": "Empresa de Pruebas SA",
        "year": 2026,
        "month": 9,
        "establishments": ("001",),
    }
    values.update(kw)
    return Ats(**values)


def _sale(**kw):
    values = {
        "customer_id_type": "04",
        "customer_id": "1799004018001",
        "doc_type": "18",
        "emission": "F",
        "establishment": "001",
        "base_taxed": D("100.00"),
        "iva": D("12.00"),
    }
    values.update(kw)
    return AtsSale(**values)


def _totals(sales):
    node = etree.fromstring(build_ats(_ats(sales=sales)))
    return node.findtext("totalVentas"), node.findtext(
        "ventasEstablecimiento/ventaEst/ventasEstab"
    )


def test_electronic_documents_are_left_out_of_the_total_sales():
    # DIMM: "El valor de TOTAL DE VENTAS [300.00] es diferente a la sumatoria de las
    # VENTAS [100.00]" -- since 2016 only physical (F) documents add up (catálogo:
    # "Solo Facturación Física F"), and ventasEstab must equal totalVentas.
    total, estab = _totals(
        (_sale(emission="F"), _sale(emission="E", base_taxed=D("200.00")))
    )
    assert (total, estab) == ("100.00", "100.00")


def test_a_type_41_sale_is_not_added_to_the_total_sales():
    # DIMM only sums 05/18/44/49/50/52/370/371/373 (less 04/47/51), physical only.
    total, estab = _totals((_sale(), _sale(doc_type="41", base_taxed=D("80.00"))))
    assert (total, estab) == ("100.00", "100.00")


def test_support_code_08_is_not_allowed_for_a_reimbursement_invoice():
    # DIMM: "El CODIGO DE SUSTENTO TRIBUTARIO reportado [08] no es permitido para
    # COMPRAS con comprobantes de TIPO [41]" (Tabla 5: 08 lists 1,2,3,4,5,21,294,344).
    from sri_ec.ats import AtsReimbursement

    reimbursed = AtsReimbursement(
        doc_type="01", supplier_id_type="01", supplier_id="1799004018001",
        establishment="003", emission_point="004", sequential="000000008",
        issue_date=date(2026, 9, 3),
        authorization="0309202601179900401800120030040000000081234567817",
        base_taxed=D("50.00"), iva=D("6.00"),
    )  # fmt: skip
    with pytest.raises(AtsError):
        AtsPurchase(
            support_code="08", supplier_id_type="01", supplier_id="1799004018001",
            doc_type="41", accounting_date=date(2026, 9, 10), establishment="001",
            emission_point="002", sequential="000000123", issue_date=date(2026, 9, 8),
            authorization="0809202601179900401800120010020000001231234567818",
            base_taxed=D("100.00"), iva=D("12.00"), reimbursements=(reimbursed,),
        )  # fmt: skip


def test_tabla_5_covers_every_support_code_with_known_purchase_types():
    from sri_ec.catalogs import (
        ATS_PURCHASE_DOC_TYPES,
        SUPPORT_CODE_DOC_TYPES,
        SUPPORT_CODES,
    )

    assert set(SUPPORT_CODE_DOC_TYPES) == set(SUPPORT_CODES)
    for allowed in SUPPORT_CODE_DOC_TYPES.values():
        assert set(allowed) <= set(ATS_PURCHASE_DOC_TYPES)


def test_support_code_08_is_still_allowed_for_an_invoice():
    bought = AtsPurchase(
        support_code="08", supplier_id_type="01", supplier_id="1799004018001",
        doc_type="01", accounting_date=date(2026, 9, 10), establishment="001",
        emission_point="002", sequential="000000123", issue_date=date(2026, 9, 8),
        authorization="0809202601179900401800120010020000001231234567818",
        base_taxed=D("100.00"), iva=D("15.00"),
    )  # fmt: skip
    assert bought.support_code == "08"
